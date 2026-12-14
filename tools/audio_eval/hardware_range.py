"""Measure fixed-gain hardware dynamic range from quiet and stepped-tone PCM."""

import argparse
import csv
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy import optimize, signal

from benchmark import json_output, sha
from evaluate import RATE, write_csv
from metrics import db_power, power

PCM_BITS = {"PCM_16": 16, "PCM_24": 24, "PCM_32": 32}


def fixed_gain_capture(path, channel):
    with sf.SoundFile(path) as audio:
        bits = PCM_BITS.get(audio.subtype)
        if audio.samplerate != RATE or bits is None or not 1 <= channel <= audio.channels:
            raise ValueError(f"{path}: expected 16 kHz PCM16/24/32 with channel {channel}")
        return audio.read(always_2d=True)[:, channel - 1], bits


def clipped(samples, bits):
    return bool(np.any((samples <= -1) | (samples >= 1 - 2**(1 - bits))))


def tone_power(samples, nominal_hz, tolerance_hz):
    """Fit the fundamental near the expected frequency and return its residual."""
    time = np.arange(len(samples)) / RATE
    centered = samples - np.mean(samples)
    if not np.any(centered):
        return 0.0, 0.0, nominal_hz
    # Find the right main lobe before fitting off-bin frequencies. The capture
    # and tone generator need not use the same sample clock.
    frequencies, spectrum = signal.periodogram(centered, RATE, window="hann",
                                                nfft=4 * len(samples))
    low, high = nominal_hz - tolerance_hz, nominal_hz + tolerance_hz
    candidates = np.flatnonzero((frequencies >= low) & (frequencies <= high))
    if not len(candidates):
        raise ValueError("tone tolerance is too narrow for this step duration")
    coarse = frequencies[candidates[np.argmax(spectrum[candidates])]]

    def fit(frequency):
        phase = 2 * np.pi * frequency * time
        basis = np.column_stack((np.sin(phase), np.cos(phase), np.ones(len(time))))
        coef = np.linalg.lstsq(basis, samples, rcond=None)[0]
        fundamental = basis[:, :2] @ coef[:2]
        return power(fundamental), power(samples - fundamental - coef[2])

    span = RATE / len(samples)
    optimum = optimize.minimize_scalar(lambda frequency: fit(frequency)[1],
                                       bounds=(max(low, coarse - span), min(high, coarse + span)),
                                       method="bounded")
    fundamental, residual = fit(optimum.x)
    return fundamental, residual, float(optimum.x)


def analyze(noise, tones, bits, steps, tone_hz, tolerance_hz, thdn_limit_db):
    if len(noise) < RATE or clipped(noise, bits):
        raise ValueError("quiet capture must contain at least one second without clipping")
    noise_power = power(noise - np.mean(noise))
    noise_dbfs = db_power(noise_power)
    if noise_dbfs is None:
        raise ValueError("quiet capture has no measurable noise floor")
    limit = 10**(thdn_limit_db / 10)
    rows = []
    previous_end, previous_spl = 0, -np.inf
    for step in steps:
        start, end = (round(float(step[key]) * RATE) for key in ("start_s", "end_s"))
        spl = float(step["input_db_spl"])
        if (not previous_end <= start < end <= len(tones) or end - start < RATE // 4
                or not np.isfinite(spl) or spl <= previous_spl):
            raise ValueError("tone steps must be non-overlapping, at least 250 ms, and strictly increasing in dB SPL")
        previous_end, previous_spl = end, spl
        samples = tones[start:end]
        fundamental, residual, frequency = tone_power(samples, tone_hz, tolerance_hz)
        is_clipped = clipped(samples, bits)
        passed = bool(not is_clipped and fundamental > noise_power and residual <= limit * fundamental)
        rows.append(dict(start_s=start / RATE, end_s=end / RATE, input_db_spl=spl,
                         fitted_tone_hz=frequency, fundamental_dbfs=db_power(fundamental),
                         thdn_db=db_power(residual / fundamental) if fundamental > 0 else None,
                         clipped=is_clipped, passed=passed))
    if not rows:
        raise ValueError("no tone steps supplied")
    passing = [row for row in rows if row["passed"]]
    best = passing[-1] if passing else None
    next_step = next((row for row in rows if best and row["input_db_spl"] > best["input_db_spl"]), None)
    return rows, dict(
        noise_dbfs=noise_dbfs,
        max_passing_tone_dbfs=best["fundamental_dbfs"] if best else None,
        max_passing_input_db_spl=best["input_db_spl"] if best else None,
        next_failing_input_db_spl=next_step["input_db_spl"] if next_step else None,
        dynamic_range_db=best["fundamental_dbfs"] - noise_dbfs if best else None,
        status="bracketed" if next_step else "lower_bound" if best else "no_passing_step",
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--noise", type=Path, required=True, help="quiet PCM WAV at fixed gain")
    parser.add_argument("--tones", type=Path, required=True, help="stepped-tone PCM WAV at the same gain")
    parser.add_argument("--steps", type=Path, required=True, help="CSV: start_s,end_s,input_db_spl")
    parser.add_argument("--gain-label", required=True, help="identify channel path and fixed gain setting for provenance")
    parser.add_argument("--channel", type=int, default=1, help="1-based channel in both captures")
    parser.add_argument("--tone-hz", type=float, default=1000)
    parser.add_argument("--tone-tolerance-hz", type=float, default=5)
    parser.add_argument("--thdn-limit-db", type=float, default=-40, help="maximum THD+N; −40 dB is 1%%")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if not (0 < args.tone_tolerance_hz and 0 < args.tone_hz - args.tone_tolerance_hz
            and args.tone_hz + args.tone_tolerance_hz < RATE / 2
            and np.isfinite(args.thdn_limit_db) and args.thdn_limit_db < 0):
        parser.error("invalid tone frequency, tolerance or THD+N limit")
    try:
        noise, bits = fixed_gain_capture(args.noise, args.channel)
        tones, tone_bits = fixed_gain_capture(args.tones, args.channel)
        if bits != tone_bits:
            raise ValueError("quiet and tone captures must have the same PCM format")
        with args.steps.open(newline="", encoding="utf-8-sig") as stream:
            steps = csv.DictReader(stream)
            if not {"start_s", "end_s", "input_db_spl"}.issubset(steps.fieldnames or []):
                raise ValueError("steps CSV requires start_s,end_s,input_db_spl")
            rows, summary = analyze(noise, tones, bits, steps, args.tone_hz,
                                    args.tone_tolerance_hz, args.thdn_limit_db)
        args.out.mkdir(parents=True, exist_ok=False)
        write_csv(args.out / "steps.csv", rows)
        json_output(args.out / "summary.json", summary)
        json_output(args.out / "run.json", dict(
            channel=args.channel, gain_label=args.gain_label, tone_hz=args.tone_hz,
            tone_tolerance_hz=args.tone_tolerance_hz, thdn_limit_db=args.thdn_limit_db,
            inputs={key: {"path": str(path.resolve()), "sha256": sha(path)}
                    for key, path in (("noise", args.noise), ("tones", args.tones), ("steps", args.steps))},
            tool_sha256=sha(Path(__file__)),
        ))
    except (OSError, ValueError, RuntimeError) as error:
        parser.exit(1, f"hardware dynamic-range measurement failed: {error}\n")


if __name__ == "__main__":
    main()

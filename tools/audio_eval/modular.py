"""Resolve a configurable Satellite1 host pipeline and render PCM without STT."""

import argparse
import json
import math
import re
import subprocess
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy import signal

from evaluate import RATE, render

AEC_MODES = {"fixed_delay", "adec", "adec_alt_arch"}
STAGES = ("aec", "ic", "ns", "agc")


class PipelineConfigurationError(ValueError):
    """The host replay rejected a configuration before processing audio."""


def object_settings(value, name):
    if not isinstance(value, dict):
        raise ValueError(f"{name}: expected an object")
    return dict(value)


def switch(value, name):
    if isinstance(value, bool):
        return value, {}
    settings = object_settings(value, name)
    enabled = settings.pop("enabled", True)
    if not isinstance(enabled, bool):
        raise ValueError(f"{name}.enabled: expected true or false")
    return enabled, settings if enabled else {}


def check_keys(settings, allowed, name):
    unexpected = set(settings) - set(allowed)
    if unexpected:
        raise ValueError(f"{name}: unknown settings {', '.join(sorted(unexpected))}")


def number(value, lower, upper, name):
    if type(value) not in (int, float) or not lower <= value <= upper:
        raise ValueError(f"{name}: expected a number in [{lower}, {upper}]")
    return value


def routes(value, allowed, name):
    if not isinstance(value, list) or len(value) != 2:
        raise ValueError(f"{name}: expected two output lanes")
    for lane in value:
        if not isinstance(lane, list):
            raise ValueError(f"{name}: expected one array of taps per output lane")
        for tap in lane:
            if not isinstance(tap, list) or len(tap) != 3 or type(tap[0]) is not int or tap[0] not in allowed:
                raise ValueError(f"{name}: expected [channel, weight, delay_samples] taps for channels {allowed}")
            number(tap[1], -1, 1, f"{name} weight")
            number(tap[2], 0, RATE, f"{name} delay_samples")
        if math.fsum(abs(weight) for _, weight, _ in lane) > 1 + 1e-12:
            raise ValueError(f"{name}: absolute weights in each lane must sum to at most 1")
    return value


def beams(settings):
    """Fixed look/reference beams on the E/W/N/S azimuths of the array."""
    check_keys(settings, ("azimuth_deg", "reference_azimuth_deg", "radius_mm", "sound_speed_m_s"),
               "input.beamforming")
    azimuth = number(settings.get("azimuth_deg", 0), -360, 360, "beamforming azimuth")
    reference = number(settings.get("reference_azimuth_deg", (azimuth + 180) % 360),
                       -360, 360, "beamforming reference azimuth")
    radius = number(settings.get("radius_mm", 32.08), 1, 100, "beamforming radius")
    speed = number(settings.get("sound_speed_m_s", 343), 280, 380, "beamforming sound speed")
    offset = RATE * radius / (1000 * speed)
    return [[[ch, 0.25, offset * (1 + math.cos(math.radians(direction - mic)))]
             for ch, mic in enumerate((0, 180, 90, 270))] for direction in (azimuth, reference)]


def resolve_pipeline(config, runner_root):
    config = object_settings(config, "pipeline")
    check_keys(config, (*STAGES, "input", "filter"), "pipeline")
    runner_name = "fixed_delay"
    options = []
    for stage in STAGES:
        enabled, params = switch(config.get(stage, True), stage)
        options.append(f"{stage}.enabled={int(enabled)}")
        if stage == "aec" and enabled:
            runner_name = params.pop("mode", runner_name)
            if not isinstance(runner_name, str) or runner_name not in AEC_MODES:
                raise ValueError("aec.mode: use fixed_delay, adec, or adec_alt_arch")
        if stage == "agc" and enabled:
            mode = params.pop("mode", "asr")
            if mode not in ("asr", "fixed"):
                raise ValueError("agc.mode: use asr or fixed")
            options.append(f"agc.fixed={int(mode == 'fixed')}")
        for key, value in params.items():
            if not re.fullmatch(r"[a-z][a-z0-9_]*", key) or type(value) not in (bool, int, float):
                raise ValueError(f"{stage}.{key}: expected a named numeric or boolean parameter")
            if type(value) is float and not math.isfinite(value):
                raise ValueError(f"{stage}.{key}: expected a finite parameter")
            options.append(f"{stage}.{key}={int(value) if isinstance(value, bool) else value}")

    routing = object_settings(config.get("input", {}), "input")
    check_keys(routing, ("microphones", "references", "gain_db", "beamforming"), "input")
    beam_enabled, beam_settings = switch(routing.get("beamforming", False), "input.beamforming")
    if beam_enabled and "microphones" in routing:
        raise ValueError("input: use beamforming or explicit microphone taps, not both")
    microphones = (beams(beam_settings) if beam_enabled else routing.get("microphones", [[[0, 1, 0]], [[1, 1, 0]]]))
    references = routing.get("references", [[[4, 1, 0]], [[5, 1, 0]]])
    gain = number(routing.get("gain_db", 0), -120, 120, "input.gain_db")
    filter_enabled, filt = switch(config.get("filter", False), "filter")
    if filter_enabled:
        check_keys(filt, ("type", "cutoff_hz", "order"), "filter")
        kind = filt.get("type", "highpass")
        order = filt.get("order", 2)
        if kind not in ("highpass", "lowpass") or type(order) is not int or not 1 <= order <= 8:
            raise ValueError("filter: expected highpass or lowpass and integer order 1–8")
        cutoff = number(filt.get("cutoff_hz", 80), 1, RATE / 2 - 1, "filter.cutoff_hz")
        filt = {"type": kind, "cutoff_hz": cutoff, "order": order}
    return dict(runner=str((runner_root / f"{runner_name}_replay").resolve(strict=True)),
                options=options, microphones=routes(microphones, (0, 1, 2, 3), "input.microphones"),
                references=routes(references, (4, 5), "input.references"), gain_db=gain,
                filter=filt if filter_enabled else None)


def delay_samples(samples, delay):
    if not delay:
        return samples
    source = np.pad(samples, (1, 0))
    return np.interp(np.arange(len(samples)) + 1 - delay, np.arange(len(source)), source, left=0)


def render_pipeline(capture, pipeline, directory):
    def lane(taps, gain):
        if len(taps) == 1 and taps[0][1:] == [1, 0] and gain == 1:
            return capture[:, taps[0][0]]
        mixed = np.zeros(len(capture))
        for channel, weight, delay in taps:
            mixed += weight * delay_samples(capture[:, channel], delay)
        return np.rint(mixed * gain).clip(-2**31, 2**31 - 1).astype(np.int32)

    mic_gain = 10 ** (pipeline["gain_db"] / 20)
    routed = capture.copy()
    for channel, taps in enumerate(pipeline["microphones"]):
        routed[:, channel] = lane(taps, mic_gain)
    for channel, taps in enumerate(pipeline["references"], 4):
        routed[:, channel] = lane(taps, 1)
    try:
        output = render(Path(pipeline["runner"]), "agc", routed, directory, pipeline["options"],
                        capture_errors=True)
    except subprocess.CalledProcessError as error:
        if error.returncode == 2:
            detail = error.stderr.decode(errors="replace").strip()
            raise PipelineConfigurationError(f"host replay rejected the supplied stage settings: {detail}") from error
        if error.stderr:
            raise RuntimeError(error.stderr.decode(errors="replace").strip()) from error
        raise
    if filt := pipeline["filter"]:
        sos = signal.butter(filt["order"], filt["cutoff_hz"], filt["type"], fs=RATE, output="sos")
        output = np.rint(signal.sosfilt(sos, output)).clip(-2**31, 2**31 - 1).astype(np.int32)
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path)
    parser.add_argument("--config", type=Path, required=True, help="JSON file containing one pipeline object")
    parser.add_argument("--runner-root", type=Path, default=Path("build/audio-eval"))
    parser.add_argument("--out", type=Path, required=True, help="mono PCM32 WAV output")
    args = parser.parse_args()
    try:
        pipeline = resolve_pipeline(json.loads(args.config.read_text(encoding="utf-8")), args.runner_root)
        with sf.SoundFile(args.capture) as audio:
            if audio.samplerate != RATE or audio.channels != 6 or audio.subtype != "PCM_32":
                raise ValueError("expected six-channel 16 kHz PCM32 capture")
            capture = audio.read(dtype="int32")
        args.out.parent.mkdir(parents=True, exist_ok=True)
        output = render_pipeline(capture, pipeline, args.out.parent)
        sf.write(args.out, output, RATE, format="WAV", subtype="PCM_32")
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        parser.exit(1, f"modular replay failed: {error}\n")


if __name__ == "__main__":
    main()

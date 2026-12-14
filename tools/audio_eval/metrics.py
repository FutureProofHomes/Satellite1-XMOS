"""Signal diagnostics for mono 16 kHz replay outputs."""

import numpy as np
from scipy import signal

from evaluate import RATE

BANDS = ((80, 250), (250, 500), (500, 1000), (1000, 2000), (2000, 4000), (4000, 7600))
BAND_FIELDS = tuple(f"band_{low}_{high}_relative_db" for low, high in BANDS)
SIGNAL_FIELDS = (
    "snr_est_db", "snr_db", "sir_db", "si_sdr_db", "stoi", "estoi", "srmr",
    "drr_db", "mel_distance_db", "active_dbfs", "noise_dbfs", "peak_dbfs",
    "clipping_rate", "speech_level_range_db", "frequency_response_error_db", *BAND_FIELDS,
)


def db_power(power):
    return float(10 * np.log10(power)) if np.isfinite(power) and power > 0 else None


def power(samples):
    return np.mean(np.square(samples)) if len(samples) else 0


def ratio_db(numerator, denominator):
    return db_power(numerator / denominator) if denominator > 0 else None


def block_powers(samples):
    """Mean-square level of each complete 100 ms block."""
    block_size = RATE // 10
    blocks = samples[:len(samples) // block_size * block_size].reshape(-1, block_size)
    return np.mean(blocks**2, axis=1)


def active_level(samples):
    """90th percentile of 100 ms RMS using only complete blocks."""
    levels = block_powers(samples)
    return float(np.percentile(levels, 90)) if len(levels) else power(samples)


def speech_level_range(windows, noise_power):
    """P95 minus P10 of speech-block RMS levels in dBFS."""
    blocks = [block_powers(window) for window in windows]
    if not blocks:
        return None
    levels = np.concatenate(blocks)
    if len(levels) < 10:
        return None
    # An annotated utterance can contain pauses. Screen out quiet blocks
    # relative to the utterance and, when available, the measured background.
    gate = max(np.percentile(levels, 90) * 10**(-25 / 10), noise_power * 10**(6 / 10))
    active = levels[(levels >= gate) & (levels > 0)]
    if len(active) < 10:
        return None
    low, high = np.percentile(10 * np.log10(active), [10, 95])
    return float(high - low)


def align(reference, output, output_delay):
    """Align with a measured/configured integer delay, never by maximizing a score."""
    ref_start, out_start = max(-output_delay, 0), max(output_delay, 0)
    length = max(0, min(len(reference) - ref_start, len(output) - out_start))
    return reference[ref_start:ref_start + length], output[out_start:out_start + length]


def mel_distance(reference, output):
    # Log-mel spectrogram distance after global RMS matching to the reference.
    # A relative floor keeps very low energy bins from dominating the score.
    def spectrum(samples):
        return np.abs(signal.stft(samples, RATE, nperseg=400, noverlap=240,
                                  nfft=512, boundary=None, padded=False)[2])**2

    mel = lambda hz: 2595 * np.log10(1 + hz / 700)
    frequencies = mel(np.fft.rfftfreq(512, 1 / RATE))
    edges = np.linspace(mel(80), mel(7600), 42)
    up = (frequencies - edges[:-2, None]) / np.diff(edges)[:-1, None]
    down = (edges[2:, None] - frequencies) / np.diff(edges)[1:, None]
    filters = np.maximum(0, np.minimum(up, down))
    ref = filters @ spectrum(reference)
    estimate = filters @ spectrum(output * np.sqrt(power(reference) / power(output)))
    floor = ref.max() * 1e-6
    return float(np.sqrt(np.mean((10 * np.log10(np.maximum(ref, floor)) -
                                  10 * np.log10(np.maximum(estimate, floor)))**2)))


def measure(samples, active, background, references, enable_srmr, *, speech_windows=None):
    results = dict.fromkeys(SIGNAL_FIELDS)
    results.update(active_dbfs=db_power(active_level(active)), peak_dbfs=db_power(
        float(np.max(np.abs(samples)))**2),
        clipping_rate=float(np.mean((samples <= -1) | (samples >= 1 - 2**-31))))
    noise_power = 0
    if len(background):
        noise_power = power(background - np.mean(background))
        active_power = power(active - np.mean(active))
        results["noise_dbfs"] = db_power(noise_power)
        results["snr_est_db"] = ratio_db(active_power - noise_power, noise_power)
    results["speech_level_range_db"] = speech_level_range(
        (active,) if speech_windows is None else speech_windows, noise_power)

    if len(active) >= 512 and power(active) > 0:
        freq, psd = signal.welch(active, RATE, nperseg=512)
        total = np.sum(psd[(freq >= 80) & (freq < 7600)])
        for field, (low, high) in zip(BAND_FIELDS, BANDS):
            results[field] = ratio_db(np.sum(psd[(freq >= low) & (freq < high)]), total)
    if enable_srmr and len(active) >= RATE and power(active) > 0:
        from srmrpy import srmr

        value = srmr(active, RATE, fast=True)[0]
        results["srmr"] = float(value) if np.isfinite(value) else None

    if "clean" in references:
        clean, output = align(references["clean"], samples, references["delay_samples"])
        if len(clean) >= RATE // 2 and power(clean) > 0 and power(output) > 0:
            target = clean - clean.mean()
            estimate = output - output.mean()
            if power(target) > 0:
                projection = target * (np.dot(target, estimate) / np.dot(target, target))
                results["si_sdr_db"] = ratio_db(power(projection), power(estimate - projection))
            from pystoi import stoi

            for key, extended in (("stoi", False), ("estoi", True)):
                results[key] = float(stoi(clean, output, RATE, extended=extended))
            results["mel_distance_db"] = mel_distance(clean, output)

    if "speech_component" in references:
        desired = power(references["speech_component"])
        for field, component in (("snr_db", "noise_component"), ("sir_db", "interference_component")):
            if component in references:
                results[field] = ratio_db(desired, power(references[component]))
    if "rir" in references:
        start, end = references["direct_samples"]
        rir = references["rir"]
        if not 0 <= start < end <= len(rir):
            raise ValueError("invalid RIR direct_samples interval")
        results["drr_db"] = ratio_db(np.sum(rir[start:end]**2),
                                     np.sum(rir[:start]**2) + np.sum(rir[end:]**2))
    if "frequency_response" in references:
        measured = np.asarray(references["frequency_response"], dtype=float)
        if measured.ndim != 2 or measured.shape[1] != 3 or not np.isfinite(measured).all():
            raise ValueError("frequency_response expects [Hz, measured dB, target dB] rows")
        speech = measured[(measured[:, 0] >= 250) & (measured[:, 0] <= 4000)]
        if len(speech):
            results["frequency_response_error_db"] = float(
                np.sqrt(np.mean((speech[:, 1] - speech[:, 2])**2)))
    return results

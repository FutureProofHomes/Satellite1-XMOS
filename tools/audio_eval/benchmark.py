"""Reproduce Satellite1 signal measurements and STT experiments from JSON variants."""

import argparse
import asyncio
import hashlib
import json
import os
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

import numpy as np
import soundfile as sf
from jiwer import process_characters, process_words
from scipy import signal

from evaluate import RATE, load_manifest, normalize, render, write_csv, wyoming_transcript
from metrics import SIGNAL_FIELDS, active_level, db_power, measure
from modular import delay_samples, render_pipeline, resolve_pipeline

STT_FIELDS = ("word_errors", "words", "character_errors", "characters", "wer", "cer", "token_nll")
OPTIONAL_METRICS = (
    "snr_db", "sir_db", "si_sdr_db", "stoi", "estoi", "srmr", "drr_db",
    "mel_distance_db", "frequency_response_error_db", "token_nll",
)


def sha(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def mono(path):
    samples, rate = sf.read(path, dtype="float64")
    if samples.ndim != 1 or rate != RATE or not np.isfinite(samples).all():
        raise ValueError(f"{path}: expected finite 16 kHz mono reference")
    return samples


def metric_references(take, variant, root, capture_len):
    refs = dict(take.get("references", {}).get(variant, {}))
    for key in ("clean", "speech_component", "noise_component", "interference_component", "rir"):
        if key in refs:
            path = root / refs[key]
            refs[key] = mono(path)
            if key.endswith("_component") and len(refs[key]) != capture_len:
                raise ValueError(f"{path}: component must match the capture length")
    return refs


def intervals(config, key, size):
    pairs = [(round(a * RATE), round(b * RATE)) for a, b in config.get(key, [])]
    if any(not 0 <= a < b <= size for a, b in pairs):
        raise ValueError(f"invalid {key} windows: {config.get(key)}")
    return pairs


def windowed(samples, pairs):
    return np.concatenate([samples[a:b] for a, b in pairs]) if pairs else np.empty(0)


def route_audio(capture, variant, directory, cache):
    if "resolved_pipeline" in variant:
        pipeline = variant["resolved_pipeline"]
        return render_pipeline(capture, pipeline, directory) / 2**31

    if "runner" in variant:
        pair = variant.get("pair")
        channels = [*pair, 2, 3, 4, 5] if pair is not None else list(range(6))
        key = variant["runner"], variant["stage"], tuple(channels)
        if key not in cache:
            cache[key] = render(Path(key[0]), key[1], capture[:, channels], directory) / 2**31
        samples = cache[key]
    else:
        pcm = capture.astype(np.float64) / 2**31
        taps = variant["taps"]
        weights = np.array([tap[1] for tap in taps])
        if not len(taps) or not np.isclose(np.abs(weights).sum(), 1):
            raise ValueError("mic mix absolute weights must sum to 1")
        samples = np.zeros(len(capture))
        for channel, weight, delay in taps:
            if not isinstance(channel, int) or not 0 <= channel < 4 or delay < 0:
                raise ValueError("mic taps require index 0–3 and a causal delay")
            samples += weight * delay_samples(pcm[:, channel], delay)

    if cutoff := variant.get("highpass_hz"):
        samples = signal.sosfilt(signal.butter(2, cutoff, "highpass", fs=RATE, output="sos"), samples)
    if gain := variant.get("gain_db"):
        samples = samples * 10**(gain / 20)
    if not np.isfinite(samples).all():
        raise ValueError("nonfinite audio after processing")
    return samples


def stt_scores(args, segment, samples, directory, clip_name, cache):
    # Saturate once, then use exactly the same PCM16 for the WAV and the STT API.
    pcm = np.rint(samples * 32768).clip(-32768, 32767).astype("<i2")
    clip = directory / clip_name
    sf.write(clip, pcm, RATE, subtype="PCM_16")
    key = hashlib.sha256(pcm.tobytes()).hexdigest()
    transcripts = []
    if args.wyoming or args.stt_exec:
        def decode():
            if args.wyoming:
                return asyncio.run(asyncio.wait_for(wyoming_transcript(args, pcm), timeout=120))
            return subprocess.check_output(
                [args.stt_exec.resolve(), clip.resolve()], encoding="utf-8", timeout=120)

        store = getattr(args, "transcript_store", None)
        if store is not None:
            transcripts = [store.get(key, repeat, decode).strip() for repeat in range(args.repeats)]
        else:
            if key not in cache:
                cache[key] = decode()
            transcripts = [cache[key].strip()]
    result = dict.fromkeys(STT_FIELDS)
    reference = normalize(segment.spoken)
    if transcripts and reference:
        hypotheses = [normalize(text) for text in transcripts]
        references = [reference] * len(transcripts)
        for alignment, errors, count, rate in (
            (process_words(references, hypotheses), "word_errors", "words", "wer"),
            (process_characters(references, hypotheses), "character_errors", "characters", "cer"),
        ):
            result[errors] = alignment.substitutions + alignment.deletions + alignment.insertions
            result[count] = alignment.hits + alignment.substitutions + alignment.deletions
            result[rate] = getattr(alignment, rate)
    return dict(transcript=transcripts[0] if transcripts else None,
                transcript_repeats=json.dumps(transcripts, ensure_ascii=False) if len(transcripts) > 1 else None,
                clip=str(clip.relative_to(args.out)), pcm_sha256=key, **result)


def benchmark_take(args, measurement_root, variants, item):
    index, (wav, segments), take = item
    directory = args.out / f"take-{index:03d}"
    directory.mkdir()
    with sf.SoundFile(wav) as audio:
        if audio.samplerate != RATE or audio.channels != 6 or audio.subtype != "PCM_32":
            raise ValueError(f"{wav}: expected 16 kHz six-channel PCM32")
        capture = audio.read(dtype="int32")
    if any(segment.end > len(capture) for segment in segments):
        raise ValueError(f"{wav}: annotation extends past the end of the recording")
    active = intervals(take, "speech", len(capture))
    noise = intervals(take, "background", len(capture))
    if any(a < d and c < b for a, b in active for c, d in noise):
        raise ValueError(f"{wav}: speech and background windows overlap")
    transient = round(take.get("discard_start_s", 0) * RATE)
    if not 0 <= transient < len(capture) or any(start < transient for start, _ in active + noise):
        raise ValueError(f"{wav}: invalid startup exclusion")
    capture[:transient, :4] = 0
    replay_cache, transcript_cache = {}, {}
    rows = []
    for name, variant in variants.items():
        samples = route_audio(capture, variant, directory, replay_cache)
        refs = metric_references(take, name, measurement_root, len(capture))
        clipped = samples.clip(-1, 1 - 2**-31)
        for segment in segments:
            start, end = segment.start, segment.end
            # Keep noise windows in the take; intersect speech with the labelled segment.
            speech_windows = [(max(a, start), min(b, end)) for a, b in active if a < end and b > start]
            if not active and segment.spoken:
                speech_windows = [(start, end)]
            speech = windowed(clipped, speech_windows)
            part = clipped[start:end]
            segment_refs = refs
            if start != 0 or end != len(capture):
                segment_refs = {key: value for key, value in refs.items() if key in {
                    "rir", "direct_samples", "frequency_response"}}
            metrics = measure(part, speech, windowed(clipped, noise), segment_refs, args.srmr,
                              speech_windows=(clipped[a:b] for a, b in speech_windows))
            stt_gain = 1.0
            level = active_level(speech)
            if args.match_dbfs is not None and level:
                requested = 10**(args.match_dbfs / 20) / np.sqrt(level)
                stt_gain = float(min(requested, 0.99 / np.max(np.abs(part))))
            score = stt_scores(args, segment, part * stt_gain, directory,
                               f"{segment.line}-{name}.wav", transcript_cache)
            rows.append(dict(wav=wav.name, take_id=take.get("id", wav.name), sha256=take["sha256"],
                             segment_id=segment.line, split=take["split"],
                             session_id=take.get("session_id"), speaker_id=take.get("speaker_id"),
                             variant=name, start_s=start / RATE, end_s=end / RATE,
                             situation=segment.situation, reference=segment.spoken,
                             stt_gain_db=db_power(stt_gain**2), stt_active_dbfs=db_power(level * stt_gain**2),
                             **metrics, **score))
    print(f"{wav.name}: {len(rows)} variant/segment measurements", flush=True)
    return rows


def summarize(rows, variants):
    summary, distribution = [], {}
    groups = {key: [row for row in rows if row["variant"] == key] for key in variants}
    for name, group in groups.items():
        scores = [row for row in group if row["wer"] is not None]
        totals = {key: sum(row[key] for row in scores) if scores else None for key in STT_FIELDS[:4]}
        totals["wer"] = totals["word_errors"] / totals["words"] if scores else None
        totals["cer"] = totals["character_errors"] / totals["characters"] if scores else None
        details = {}
        for key in (*SIGNAL_FIELDS, "token_nll"):
            values = [row[key] for row in group if row[key] is not None]
            quantiles = [float(q) for q in np.percentile(values, [10, 50, 90])] if values else [None] * 3
            details[key] = dict(zip(("p10", "median", "p90"), quantiles), count=len(values))
        distribution[name] = details
        summary.append(dict(variant=name, segments=len(group), **totals,
                            **{key: detail["median"] for key, detail in details.items()}))
    return summary, distribution


def json_output(path, data):
    path.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def load_config(args, config):
    all_variants = config["variants"]
    names = args.variants or list(all_variants)
    if args.baseline and args.baseline not in names:
        raise ValueError("--baseline must be among the selected variants")
    if any(not re.fullmatch(r"[a-zA-Z0-9_-]+", name) for name in names):
        raise ValueError("variant names must use letters, digits, underscores or hyphens")
    variants = {name: all_variants[name] for name in names}
    for variant in variants.values():
        if "pipeline" in variant:
            if set(variant) - {"pipeline", "runner_directory"}:
                raise ValueError("pipeline variants cannot be combined with legacy runner, taps or gain settings")
            directory = args.runner_root / variant.get("runner_directory", "build/audio-eval")
            variant["resolved_pipeline"] = resolve_pipeline(variant["pipeline"], directory)
        elif "runner" in variant:
            variant["runner"] = str((args.runner_root / variant["runner"]).resolve(strict=True))
    return variants


def report(path, summary, baseline_name):
    def value(number, scale=1):
        return "N/A" if number is None else f"{scale * number:.2f}"

    lines = ["| Variant | WER % | CER % | SNR est. dB | SRMR | Speech dBFS | Speech range dB | Peak dBFS | Clipped % |",
             "|---|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for row in summary:
        lines.append("| " + " | ".join([row["variant"], value(row["wer"], 100), value(row["cer"], 100),
                     *[value(row[key]) for key in ("snr_est_db", "srmr", "active_dbfs",
                                                   "speech_level_range_db", "peak_dbfs")],
                     value(row["clipping_rate"], 100)]) + " |")
    scored = [row for row in summary if row["wer"] is not None]
    if baseline_name and scored:
        baseline = next(row for row in scored if row["variant"] == baseline_name)
        best = min(scored, key=lambda row: (row["wer"], row["cer"]))
        current = scored[-1]
        lines += ["", f"Current: `{current['variant']}`. Best in this run: `{best['variant']}`.", "",
                  "| Metric | Baseline | Current Iteration | Best Variant | Improvement (best − baseline) |",
                  "|---|---:|---:|---:|---:|"]
        for key in ("wer", "cer", "snr_est_db", "active_dbfs", "speech_level_range_db", "peak_dbfs", "clipping_rate",
                    *OPTIONAL_METRICS):
            scale = 100 if key in {"wer", "cer", "clipping_rate"} else 1
            delta = best[key] - baseline[key] if best[key] is not None and baseline[key] is not None else None
            lines.append(f"| {key} | {value(baseline[key], scale)} | {value(current[key], scale)} | "
                         f"{value(best[key], scale)} | {value(delta, scale)} |")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def select_takes(args):
    annotations = json.loads(args.measurements.read_text()) if args.measurements else {}
    root = args.measurements.parent if args.measurements else args.manifest.parent
    takes, _ = load_manifest(args.manifest)
    items = []
    for index, (wav, segments) in enumerate(takes.items(), 1):
        key = Path(os.path.relpath(wav, args.manifest.resolve().parent)).as_posix()
        take = {"split": "all", **annotations.get(key, {})}
        if args.split is None or take["split"] == args.split:
            for field in ("session_id", "speaker_id"):
                if field in take and (not isinstance(take[field], str) or not take[field].strip()):
                    raise ValueError(f"{key}: {field} must be a nonempty string")
                if field in take:
                    take[field] = take[field].strip()
            items.append((index, (wav, segments), {**take, "id": key, "sha256": sha(wav)}))
    if not items:
        raise ValueError(f"{args.manifest}: no takes selected")
    return root, items


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--measurements", type=Path, help="background/speech windows, splits and references")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--runner-root", type=Path, default=Path.cwd())
    parser.add_argument("--split", help="evaluate only the named split")
    parser.add_argument("--variants", nargs="+", help="evaluate only these configured variants")
    parser.add_argument("--baseline", help="name of baseline variant for the Markdown deltas")
    parser.add_argument("--jobs", type=int, default=1)
    parser.add_argument("--match-dbfs", type=float, help="offline STT-only level match, capped at peak headroom")
    parser.add_argument("--srmr", action="store_true", help="compute optional SRMRpy estimate")
    backend = parser.add_mutually_exclusive_group()
    backend.add_argument("--wyoming")
    backend.add_argument("--stt-exec", type=Path)
    parser.add_argument("--language", default="de")
    parser.add_argument("--model")
    args = parser.parse_args()

    try:
        run_benchmark(args, json.loads(args.config.read_text()))
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        parser.exit(1, f"audio benchmark failed: {error}\n")


def run_benchmark(args, config, dataset=None):
    variants = load_config(args, config)
    root, items = dataset if dataset is not None else select_takes(args)
    args.out.mkdir(parents=True, exist_ok=False)
    packages = {}
    for name in ("numpy", "scipy", "soundfile", "jiwer", "pystoi", "srmrpy", "wyoming"):
        try:
            packages[name] = version(name)
        except PackageNotFoundError:
            packages[name] = None
    json_output(args.out / "run.json", dict(
        variants=variants, config_sha256=sha(args.config) if args.config else None,
        manifest=str(args.manifest.resolve()), manifest_sha256=sha(args.manifest),
        measurements_sha256=sha(args.measurements) if args.measurements else None,
        inputs={str(wav): take for _, (wav, _), take in items},
        reference_hashes={str(root / name): sha(root / name)
                          for _, _, take in items
                          for refs in take.get("references", {}).values()
                          for key, name in refs.items()
                          if key in {"clean", "speech_component", "noise_component",
                                     "interference_component", "rir"}},
        runner_hashes={v["runner"]: sha(Path(v["runner"])) for v in
                       (item.get("resolved_pipeline", item) for item in variants.values()) if "runner" in v},
        stt_exec_sha256=sha(args.stt_exec) if args.stt_exec else None,
        stt_exec=str(args.stt_exec) if args.stt_exec else None, wyoming=args.wyoming,
        language=args.language, model=args.model, match_dbfs=args.match_dbfs,
        baseline=args.baseline, split=args.split, srmr=args.srmr, packages=packages,
        repeats=getattr(args, "repeats", 1), stt_revision=getattr(args, "stt_revision", None),
        tool_hashes={name: sha(Path(__file__).with_name(name))
                     for name in ("benchmark.py", "metrics.py", "evaluate.py", "modular.py")},
    ))
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        rows = [row for group in pool.map(
            lambda item: benchmark_take(args, root, variants, item), items) for row in group]
    write_csv(args.out / "segments.csv", rows)
    summary, distribution = summarize(rows, variants)
    write_csv(args.out / "summary.csv", summary)
    json_output(args.out / "distribution.json", distribution)
    report(args.out / "summary.md", summary, args.baseline)
    return rows, summary


if __name__ == "__main__":
    main()

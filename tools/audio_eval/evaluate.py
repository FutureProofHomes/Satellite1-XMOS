"""Replay labelled Satellite1 captures and compare mono outputs on the same STT."""

import argparse
import asyncio
import csv
import hashlib
import json
import math
import re
import subprocess
import tempfile
import unicodedata
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import soundfile as sf


RATE = 16000
FIELDS = ("wav", "start_s", "end_s", "situation", "spoken", "command", "alternatives")


def normalize(text):
    return " ".join(re.findall(r"\w+", unicodedata.normalize("NFKC", text).casefold()))


@dataclass
class Segment:
    line: int
    start: int
    end: int
    situation: str
    spoken: str
    command: str


def load_manifest(path):
    takes = defaultdict(list)
    vocabulary = {}
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if not set(FIELDS).issubset(reader.fieldnames or []):
            raise ValueError(f"{path}: required columns: {', '.join(FIELDS)}")
        for row in reader:
            try:
                wav, start, end, situation, spoken, command, alternatives = (
                    row[key].strip() for key in FIELDS
                )
                start, end = round(float(start) * RATE), round(float(end) * RATE)
                if not wav or not 0 <= start < end:
                    raise ValueError("expected a WAV and 0 <= start_s < end_s")
                if situation not in {"playback_only", "speech_only", "speech_over_playback"}:
                    raise ValueError("unknown situation")
                if situation == "playback_only":
                    if spoken or command or alternatives:
                        raise ValueError("playback_only requires empty speech and command fields")
                elif not normalize(spoken) or not command:
                    raise ValueError("speech requires spoken text and a command including its slots")
                if command:
                    for form in [spoken, *filter(None, alternatives.split("|"))]:
                        key = normalize(form)
                        if not key or vocabulary.setdefault(key, command) != command:
                            raise ValueError(f"empty or ambiguous command wording: {form!r}")
                take = (path.parent / wav).resolve()
                takes[take].append(Segment(reader.line_num, start, end, situation, spoken, command))
            except (ValueError, AttributeError, OverflowError) as exc:
                raise ValueError(f"{path}:{reader.line_num}: {exc}") from exc
    if not takes:
        raise ValueError(f"{path}: no segments")
    return takes, vocabulary


def render(runner, stage, capture, directory, options=(), *, capture_errors=False):
    # File output keeps any library diagnostics off the PCM stream.
    with tempfile.TemporaryDirectory(dir=directory) as tmp:
        pcm = Path(tmp) / "output.s32"
        subprocess.run([runner, stage, pcm, *options], input=capture.tobytes(), check=True,
                       stderr=subprocess.PIPE if capture_errors else None)
        if pcm.stat().st_size != len(capture) * 4:
            raise ValueError(f"{runner}: expected one int32 sample per input frame")
        return np.fromfile(pcm, dtype="<i4")


async def wyoming_transcript(args, samples):
    from wyoming.asr import Transcribe, Transcript
    from wyoming.audio import AudioChunk, AudioStart, AudioStop
    from wyoming.client import AsyncClient

    async with AsyncClient.from_uri(args.wyoming) as client:
        await client.write_event(Transcribe(language=args.language, name=args.model).event())
        await client.write_event(AudioStart(RATE, 2, 1).event())
        for start in range(0, len(samples), 1600):
            chunk = samples[start:start + 1600].tobytes()
            await client.write_event(AudioChunk(RATE, 2, 1, chunk).event())
        await client.write_event(AudioStop().event())
        while event := await client.read_event():
            if Transcript.is_type(event.type):
                return Transcript.from_event(event).text
            if event.type == "error":
                raise RuntimeError(f"Wyoming STT: {event.data}")
        raise RuntimeError("Wyoming STT disconnected before returning a transcript")


def write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def measure_segment(args, wav, directory, name, segment, signal, vocabulary):
    clip = directory / f"row-{segment.line}-{name}.wav"
    part = signal[segment.start:segment.end]
    rms = np.sqrt(np.mean(np.square(part.astype(float) / 2**31)))
    samples = (part >> 16).astype("<i2")
    sf.write(clip, samples, RATE, subtype="PCM_16")
    text = None  # Distinguish no backend from a valid empty transcript.
    if args.wyoming:
        text = asyncio.run(asyncio.wait_for(wyoming_transcript(args, samples), timeout=120))
    elif args.stt_exec:
        text = subprocess.run(
            [args.stt_exec.resolve(), clip.resolve()], check=True,
            stdout=subprocess.PIPE, encoding="utf-8", timeout=120,
        ).stdout.strip()

    reference = normalize(segment.spoken)
    inferred = correct = word_errors = None
    if text is not None:
        hypothesis = normalize(text)
        inferred = vocabulary.get(hypothesis, "")
        if vocabulary:
            correct = inferred == segment.command
        if reference:
            from jiwer import process_words
            alignment = process_words(reference, hypothesis)
            word_errors = alignment.substitutions + alignment.deletions + alignment.insertions
    return dict(
        wav=str(wav), start_s=segment.start / RATE, end_s=segment.end / RATE,
        situation=segment.situation, spoken=segment.spoken, expected=segment.command,
        variant=name, transcript=text, matched_command=inferred, correct=correct,
        word_errors=word_errors, rms_dbfs=round(20 * math.log10(rms), 2) if rms else "-inf",
        clip=str(clip.relative_to(args.out)), change="",
    )


def summarize(rows):
    groups = defaultdict(list)
    for row in rows:
        groups[(row["situation"], row["variant"])].append(row)
    totals = []
    for (situation, name), group in sorted(groups.items()):
        words = sum(len(normalize(row["spoken"]).split()) for row in group)
        errors = sum(row["word_errors"] or 0 for row in group)
        scored = group[0]["transcript"] is not None
        correct = [row["correct"] for row in group if row["correct"] is not None]
        totals.append(dict(
            situation=situation, variant=name, segments=len(group),
            correct=sum(correct) if correct else None,
            nonempty_transcripts=sum(bool(row["transcript"]) for row in group) if scored else None,
            wer=errors / words if scored and words else None,
        ))
    return totals


def evaluate(args):
    takes, vocabulary = load_manifest(args.manifest)
    variants = {"baseline": (args.baseline.resolve(), "agc")}
    if args.candidate or args.candidate_stage:
        variants["candidate"] = ((args.candidate or args.baseline).resolve(), args.candidate_stage or "agc")
    # Refuse to mix a partial/old run with new results.
    args.out.mkdir(parents=True, exist_ok=False)
    rows = []
    for index, (wav, segments) in enumerate(takes.items(), start=1):
        with sf.SoundFile(wav) as audio:
            if (audio.format not in {"WAV", "WAVEX", "RF64"} or audio.channels != 6
                    or audio.samplerate != RATE or audio.subtype != "PCM_32"):
                raise ValueError(f"{wav}: expected 6 channels, 16000 Hz, signed 32-bit PCM WAV")
            capture = audio.read(dtype="int32")
        if any(segment.end > len(capture) for segment in segments):
            raise ValueError(f"{wav}: annotation extends past the end of the recording")
        directory = args.out / f"take-{index:03d}"
        directory.mkdir()
        previous = {}
        for name in ["raw", *variants]:
            if name == "raw":
                signal = capture[:, 0]
            else:
                runner, stage = variants[name]
                signal = render(runner, stage, capture, directory)
            sf.write(directory / f"{name}.wav", signal, RATE, subtype="PCM_32")
            for segment in segments:
                row = measure_segment(args, wav, directory, name, segment, signal, vocabulary)
                correct = row["correct"]
                if segment.line in previous and correct != previous[segment.line]:
                    row["change"] = "gained" if correct else "lost"
                previous[segment.line] = correct
                rows.append(row)
    write_csv(args.out / "segments.csv", rows)
    totals = summarize(rows)
    write_csv(args.out / "summary.csv", totals)
    settings = dict(manifest=str(args.manifest.resolve()),
                    manifest_sha256=hashlib.sha256(args.manifest.read_bytes()).hexdigest(),
                    wyoming=args.wyoming, model=args.model, language=args.language,
                    stt_exec=str(args.stt_exec.resolve()) if args.stt_exec else None,
                    variants={name: dict(runner=str(path), stage=stage,
                                         sha256=hashlib.sha256(path.read_bytes()).hexdigest())
                              for name, (path, stage) in variants.items()})
    (args.out / "run.json").write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")
    print(f"{len(takes)} take(s), {len(rows)} clips: {args.out / 'segments.csv'}")
    for row in totals:
        if row["correct"] is not None:
            print(f"{row['situation']:22} {row['variant']:10} {row['correct']}/{row['segments']}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--out", type=Path, required=True, help="new directory for this run")
    parser.add_argument("--baseline", type=Path, default=Path("build/audio-eval/fixed_delay_replay"))
    parser.add_argument("--candidate", type=Path, help="alternative compatible replay executable")
    parser.add_argument("--candidate-stage", choices=["aec", "ic", "ns", "agc"])
    backend = parser.add_mutually_exclusive_group()
    backend.add_argument("--wyoming", help="Assist's Wyoming STT URI, e.g. tcp://localhost:10300")
    backend.add_argument("--stt-exec", type=Path, help="program taking one WAV path, printing only transcript")
    parser.add_argument("--language", default="de")
    parser.add_argument("--model", help="Wyoming model name (default: server configuration)")
    args = parser.parse_args()
    try:
        evaluate(args)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError, ImportError) as exc:
        parser.exit(1, f"audio evaluation failed: {exc}\n")


if __name__ == "__main__":
    main()

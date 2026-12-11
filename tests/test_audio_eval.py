"""Integration checks for the optional host replay and its STT protocol."""

import asyncio
import csv
import subprocess
import sys

import pytest

from tests.conftest import PROJ_ROOT


EVALUATE = PROJ_ROOT / "tools/audio_eval/evaluate.py"
RUNNER = PROJ_ROOT / "build/audio-eval/fixed_delay_replay"


@pytest.mark.skipif(not RUNNER.exists(), reason="build the audio_eval host runner first")
def test_full_take_replay_and_command_changes(tmp_path):
    np = pytest.importorskip("numpy")
    sf = pytest.importorskip("soundfile")
    pytest.importorskip("jiwer")
    events = pytest.importorskip("wyoming.event")
    from wyoming.asr import Transcript

    # Non-frame-aligned tail; extra array mics must not leak into fixed_delay.
    capture = np.random.default_rng(42).integers(-2**23, 2**23, (16003, 6), dtype=np.int32)
    sf.write(tmp_path / "take.wav", capture, 16000, subtype="PCM_32")
    manifest = tmp_path / "labels.csv"
    manifest.write_text(
        "wav,start_s,end_s,situation,spoken,command,alternatives\n"
        "take.wav,0,.2,playback_only,,,\n"
        "take.wav,.2,.9,speech_over_playback,Timer fünfzehn Minuten,timer:15,Timer 15 Minuten\n",
        encoding="utf-8",
    )
    transcripts = iter(["", "Timer fünf Minuten", "", "Timer 15 Minuten!",
                        "Timer fünfzehn Minuten", "Timer fünf Minuten"])
    requests = []

    async def serve(reader, writer):
        types = []
        samples = bytearray()
        while event := await events.async_read_event(reader):
            types.append(event.type)
            if event.type == "audio-chunk":
                assert (event.data["rate"], event.data["width"], event.data["channels"]) == (16000, 2, 1)
                samples.extend(event.payload)
            if event.type == "audio-stop":
                break
        requests.append((types, bytes(samples)))
        await events.async_write_event(Transcript(next(transcripts)).event(), writer)
        writer.close()

    async def run():
        async with await asyncio.start_server(serve, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            process = await asyncio.create_subprocess_exec(
                sys.executable, EVALUATE, manifest, "--baseline", RUNNER,
                "--candidate-stage", "ns", "--out", tmp_path / "results",
                "--wyoming", f"tcp://127.0.0.1:{port}",
            )
            assert await asyncio.wait_for(process.wait(), 30) == 0

    asyncio.run(run())
    output = tmp_path / "results"
    with (output / "segments.csv").open() as stream:
        rows = list(csv.DictReader(stream))
    assert [row["change"] for row in rows] == ["", "", "", "gained", "lost", "lost"]
    assert len(requests) == len(rows) == 6
    for row, (types, pcm) in zip(rows, requests):
        assert types[:2] == ["transcribe", "audio-start"]
        assert types[-1] == "audio-stop"
        clip, _ = sf.read(output / row["clip"], dtype="int16")
        assert clip.tobytes() == pcm
    raw, _ = sf.read(output / "take-001/raw.wav", dtype="int32")
    np.testing.assert_array_equal(raw, capture[:, 0])
    baseline, _ = sf.read(output / "take-001/baseline.wav", dtype="int32")
    assert len(baseline) == len(raw) and np.any(baseline != raw)
    capture[:, 2:4] = 0
    comparison = tmp_path / "replay.s32"
    subprocess.run([RUNNER, "agc", comparison], input=capture.tobytes(), check=True)
    np.testing.assert_array_equal(np.fromfile(comparison, dtype="<i4"), baseline)

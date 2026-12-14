"""Integration checks for the optional host replay and its STT protocol."""

import asyncio
import csv
import json
import subprocess
import sys

import pytest

from tests.conftest import PROJ_ROOT


EVALUATE = PROJ_ROOT / "tools/audio_eval/evaluate.py"
RUNNER = PROJ_ROOT / "build/audio-eval/fixed_delay_replay"
MODULAR = PROJ_ROOT / "tools/audio_eval/modular.py"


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


@pytest.mark.skipif(not RUNNER.exists(), reason="build the audio_eval host runner first")
def test_modular_pipeline_runtime_controls(tmp_path, monkeypatch):
    np = pytest.importorskip("numpy")
    sf = pytest.importorskip("soundfile")
    pytest.importorskip("scipy")
    monkeypatch.syspath_prepend(str(MODULAR.parent))
    from evaluate import render
    from modular import render_pipeline, resolve_pipeline

    # Nonzero playback references and a partial final frame.
    rng = np.random.default_rng(42)
    capture = rng.integers(-2**22, 2**22, size=(16003, 6), dtype=np.int32)
    capture[:, 0] += np.roll(capture[:, 4], 20)
    root = RUNNER.parent
    baseline = render(RUNNER, "agc", capture, tmp_path)
    np.testing.assert_array_equal(render_pipeline(capture, resolve_pipeline({}, root), tmp_path), baseline)

    off = dict(aec=False, ic=False, ns=False, agc=False, filter=False)
    pipeline = resolve_pipeline(off, root)
    np.testing.assert_array_equal(render_pipeline(capture, pipeline, tmp_path), capture[:, 0])
    fixed = {**off, "agc": {"mode": "fixed", "gain": 2, "soft_clipping": False}}
    gained = render_pipeline(capture, resolve_pipeline(fixed, root), tmp_path)
    np.testing.assert_allclose(gained, capture[:, 0] * 2, atol=4, rtol=0)

    aec_only = {**off, "aec": {"main_phases": 4, "shadow_phases": 2, "adaptation": 1, "force_mu": 0.25}}
    echoed = render_pipeline(capture, resolve_pipeline(aec_only, root), tmp_path)
    assert len(echoed) == len(capture) and np.any(echoed != capture[:, 0])
    no_adaptation = {**off, "aec": {**aec_only["aec"], "adaptation": 2}}
    frozen = render_pipeline(capture, resolve_pipeline(no_adaptation, root), tmp_path)
    assert np.any(frozen != echoed)

    ns = {**off, "ns": {"alpha_d": 0.75, "alpha_s": 0.6, "alpha_p": 0.2, "reset_period": 1200}}
    noise_reduced = render_pipeline(capture, resolve_pipeline(ns, root), tmp_path)
    assert np.any(noise_reduced != capture[:, 0])
    ns_default = render_pipeline(capture, resolve_pipeline({**off, "ns": True}, root), tmp_path)
    assert np.any(ns_default != noise_reduced)

    ic = {**off, "ic": {"vnr": False, "adapt": False}}
    assert np.any(render_pipeline(capture, resolve_pipeline(ic, root), tmp_path) != capture[:, 0])

    routed = {**off, "input": {"microphones": [[[2, 1, 1]], [[3, 1, 0]]]}}
    mixed = render_pipeline(capture, resolve_pipeline(routed, root), tmp_path)
    np.testing.assert_array_equal(mixed, np.r_[0, capture[:-1, 2]])
    beam = {**off, "input": {"beamforming": {"azimuth_deg": 45, "radius_mm": 32.08}}}
    filtered = {**beam, "filter": {"type": "highpass", "cutoff_hz": 160}}
    beamed = render_pipeline(capture, resolve_pipeline(beam, root), tmp_path)
    assert np.any(beamed != capture[:, 0])
    assert np.any(render_pipeline(capture, resolve_pipeline(filtered, root), tmp_path) != beamed)

    bad = resolve_pipeline({**off, "ns": {"unknown": 1}}, root)
    with pytest.raises(subprocess.CalledProcessError) as error:
        render_pipeline(capture, bad, tmp_path)
    assert error.value.returncode == 2
    held_settings = resolve_pipeline({**off, "ns": {"enabled": False, "alpha_p": 0.5}}, root)
    np.testing.assert_array_equal(render_pipeline(capture, held_settings, tmp_path), capture[:, 0])

    source, config, output = (tmp_path / name for name in ("in.wav", "pipeline.json", "out.wav"))
    sf.write(source, capture, 16000, subtype="PCM_32")
    config.write_text(json.dumps(routed), encoding="utf-8")
    subprocess.run([sys.executable, MODULAR, source, "--config", config,
                    "--runner-root", root, "--out", output], check=True)
    pcm, rate = sf.read(output, dtype="int32")
    assert rate == 16000
    np.testing.assert_array_equal(pcm, mixed)

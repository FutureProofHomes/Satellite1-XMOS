"""Regression checks for reference availability, alignment and causal routing."""

import csv
import json
import subprocess
import sys

import pytest

from tests.conftest import PROJ_ROOT

TOOLS = PROJ_ROOT / "tools/audio_eval"


def test_full_benchmark_keeps_unavailable_metrics_empty(tmp_path):
    np = pytest.importorskip("numpy")
    sf = pytest.importorskip("soundfile")
    pytest.importorskip("scipy")
    pytest.importorskip("jiwer")
    rng = np.random.default_rng(42)
    samples = rng.normal(0, 0.001, (32000, 6))
    samples[8000:24000, :4] += rng.normal(0, 0.01, (16000, 4))
    sf.write(tmp_path / "take.wav", samples, 16000, subtype="PCM_32")
    manifest = tmp_path / "labels.csv"
    manifest.write_text(
        "wav,start_s,end_s,situation,spoken,command,alternatives\n"
        "take.wav,0,2,speech_only,Test vier,test,\n"
    )
    windows = tmp_path / "windows.json"
    windows.write_text(json.dumps({"take.wav": {"split": "tune", "speech": [[0.5, 1.5]],
                                                "background": [[0, 0.4], [1.6, 2]]}}))
    variants = tmp_path / "variants.json"
    variants.write_text(json.dumps({"variants": {"raw": {"taps": [[0, 1, 0]]}}}))
    output = tmp_path / "run"
    subprocess.run([sys.executable, TOOLS / "benchmark.py", manifest, "--config", variants,
                    "--measurements", windows, "--split", "tune", "--out", output],
                   check=True)
    with (output / "segments.csv").open() as stream:
        row, = csv.DictReader(stream)
    assert 18 < float(row["snr_est_db"]) < 22
    assert 0 < float(row["speech_level_range_db"]) < 2
    for metric in ("snr_db", "sir_db", "si_sdr_db", "stoi", "estoi", "srmr", "drr_db",
                   "mel_distance_db", "token_nll", "wer", "cer"):
        assert row[metric] == ""
    assert json.loads((output / "distribution.json").read_text())["raw"]["drr_db"]["count"] == 0


def test_reference_alignment_and_fractional_causal_delay(tmp_path, monkeypatch):
    np = pytest.importorskip("numpy")
    pytest.importorskip("soundfile")
    pytest.importorskip("scipy")
    pytest.importorskip("pystoi")
    pytest.importorskip("jiwer")
    monkeypatch.syspath_prepend(str(TOOLS))
    from benchmark import route_audio
    from metrics import measure

    capture = np.zeros((20, 6), dtype=np.int32)
    capture[4, 0] = 2**30
    mix = route_audio(capture, {"taps": [[0, 1, 1.5]]}, tmp_path, {})
    assert np.flatnonzero(mix).tolist() == [5, 6]
    np.testing.assert_array_equal(mix[5:7], [0.25, 0.25])
    capture[0, 0] = 2**30
    mix = route_audio(capture, {"taps": [[0, 1, 0.5]]}, tmp_path, {})
    np.testing.assert_array_equal(mix[:2], [0.25, 0.25])

    rng = np.random.default_rng(7)
    clean = rng.normal(0, 0.05, 48000)
    noise = rng.normal(0, 0.0005, len(clean))
    estimate = np.roll(clean + noise, 10)
    estimate[:10] = 0
    measured = measure(estimate, estimate, np.empty(0), {
        "clean": clean, "delay_samples": 10, "speech_component": clean,
        "noise_component": noise, "interference_component": noise * 10,
        "rir": np.array([0, 1, 0, 0.1]), "direct_samples": [1, 2],
    }, False)
    assert measured["snr_db"] == pytest.approx(40, abs=0.2)
    assert measured["sir_db"] == pytest.approx(20, abs=0.2)
    assert measured["si_sdr_db"] == pytest.approx(40, abs=0.2)
    assert measured["drr_db"] == pytest.approx(20)
    assert measured["stoi"] > 0.99
    assert measured["estoi"] > 0.99
    assert measured["mel_distance_db"] < 0.25


def test_speech_range_excludes_pauses_and_does_not_join_windows(monkeypatch):
    np = pytest.importorskip("numpy")
    pytest.importorskip("scipy")
    pytest.importorskip("soundfile")
    monkeypatch.syspath_prepend(str(TOOLS))
    from metrics import speech_level_range

    block = np.tile([1.0, -1.0], 800)
    window = np.concatenate([np.zeros(16000), np.tile(block * 0.02, 10),
                             np.tile(block * 0.2, 10)])
    assert speech_level_range([window], 0.001**2) == pytest.approx(20)
    assert speech_level_range([block[:800]] * 20, 0) is None


def test_hardware_range_rejects_distortion_and_clipping(tmp_path):
    np = pytest.importorskip("numpy")
    sf = pytest.importorskip("soundfile")
    pytest.importorskip("scipy")
    pytest.importorskip("jiwer")
    rate = 16000
    rng = np.random.default_rng(42)
    noise = rng.normal(0, 0.0001, rate)
    phase = 2 * np.pi * 1000.27 * np.arange(rate // 2) / rate
    tone = np.sin(phase)
    tones = np.concatenate([0.1 * tone, 0.5 * tone,
                            0.7 * tone + 0.08 * np.sin(3 * phase), 1.4 * tone])
    sf.write(tmp_path / "noise.wav", noise, rate, subtype="PCM_32")
    sf.write(tmp_path / "tones.wav", tones, rate, subtype="PCM_32")
    steps = tmp_path / "steps.csv"
    steps.write_text("start_s,end_s,input_db_spl\n0,.5,70\n.5,1,80\n1,1.5,85\n1.5,2,90\n")
    output = tmp_path / "hardware"
    subprocess.run([sys.executable, TOOLS / "hardware_range.py",
                    "--noise", tmp_path / "noise.wav", "--tones", tmp_path / "tones.wav",
                    "--steps", steps, "--gain-label", "synthetic 1x", "--out", output], check=True)
    result = json.loads((output / "summary.json").read_text())
    assert result["status"] == "bracketed"
    assert result["max_passing_input_db_spl"] == 80
    assert result["next_failing_input_db_spl"] == 85
    assert result["dynamic_range_db"] == pytest.approx(71, abs=0.2)
    with (output / "steps.csv").open() as stream:
        rows = list(csv.DictReader(stream))
    assert [row["passed"] for row in rows] == ["True", "True", "False", "False"]
    assert [row["clipped"] for row in rows] == ["False", "False", "False", "True"]
    assert float(rows[1]["fitted_tone_hz"]) == pytest.approx(1000.27, abs=0.01)

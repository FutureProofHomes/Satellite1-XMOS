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

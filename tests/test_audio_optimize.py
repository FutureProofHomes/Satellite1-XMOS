"""Verify conditional search, persistence, constraints and disjoint validation."""

import csv
import json
import sqlite3
import subprocess
import sys

import pytest

from tests.conftest import PROJ_ROOT

TOOLS = PROJ_ROOT / "tools/audio_eval"
RUNNERS = PROJ_ROOT / "build/audio-eval"


def test_conditional_grid_and_tpe(monkeypatch):
    optuna = pytest.importorskip("optuna")
    monkeypatch.syspath_prepend(str(TOOLS))
    from search_space import SearchSpace

    src = json.loads((TOOLS / "experiments/quiet-room-search.json").read_text())
    grid = SearchSpace(src, "grid")
    points = list(grid.grid())
    assert len(points) == 24
    assert sum("agc.gain" in point for point in points) == 20
    assert all(("agc.gain" in point) == (point["agc.mode"] == "fixed") for point in points)

    tpe = SearchSpace(src, "tpe")
    study = optuna.create_study(sampler=optuna.samplers.TPESampler(seed=3, n_startup_trials=1))
    study.enqueue_trial({"ic.enabled": False, "ns.enabled": False, "agc.mode": "fixed", "agc.gain": 64.0})
    for _ in range(3):
        trial = study.ask()
        pipeline = tpe.pipeline(trial)
        assert ("gain" in pipeline["agc"]) == (pipeline["agc"]["mode"] == "fixed")
        study.tell(trial, 0.1)
    assert study.trials[0].params["agc.gain"] == 64


@pytest.mark.skipif(not (RUNNERS / "fixed_delay_replay").exists(), reason="build the host replay first")
def test_grid_resume_cache_constraints_and_validation(tmp_path):
    np = pytest.importorskip("numpy")
    sf = pytest.importorskip("soundfile")
    pytest.importorskip("scipy")
    pytest.importorskip("jiwer")
    pytest.importorskip("optuna")
    capture = np.zeros((3203, 6), dtype=np.int32)
    capture[::2, 0] = 2**24
    sf.write(tmp_path / "tune.wav", capture, 16000, subtype="PCM_32")
    sf.write(tmp_path / "check.wav", -capture, 16000, subtype="PCM_32")
    manifest = tmp_path / "labels.csv"
    manifest.write_text(
        "wav,start_s,end_s,situation,spoken,command,alternatives\n"
        "tune.wav,0,.2,speech_only,Test vier,test,\n"
        "check.wav,0,.2,speech_only,Test vier,test,\n"
    )
    annotations = tmp_path / "split.json"
    annotations.write_text(json.dumps({
        "tune.wav": {"split": "tune", "session_id": "session-a", "speaker_id": "speaker-a"},
        "check.wav": {"split": "check", "session_id": "session-b", "speaker_id": "speaker-a"},
    }))
    recognizer = tmp_path / "recognize"
    log = tmp_path / "requests.log"
    recognizer.write_text(
        f"#!{sys.executable}\n"
        "import sys, wave, struct\n"
        "with wave.open(sys.argv[1]) as f:\n"
        "    peak = max(abs(x[0]) for x in struct.iter_unpack('<h', f.readframes(f.getnframes())))\n"
        f"with open({str(log)!r}, 'a') as f: f.write(str(peak) + '\\n')\n"
        "print('Test vier' if 450 < peak < 600 else 'Test falsch')\n"
    )
    recognizer.chmod(0o755)
    search = tmp_path / "search.json"
    base = dict(aec=False, ic=False, ns=False, agc=False)
    search.write_text(json.dumps(dict(
        baseline=base, base_pipeline={**base, "agc": {"mode": "fixed"}},
        parameters=[
            {"path": "agc.enabled", "choices": [False, True]},
            {"path": "agc.gain", "choices": [2, 3, 200, -1], "when": {"agc.enabled": [True]}},
        ],
        constraints={"max_clipping_rate": 0},
    )))
    output = tmp_path / "study"
    command = [sys.executable, TOOLS / "optimize_pipeline.py", manifest, "--search", search,
               "--runner-dir", RUNNERS, "--out", output, "--measurements", annotations,
               "--split", "tune", "--stt-exec", recognizer, "--repeats", "2"]
    subprocess.run([*command, "--trials", "1"], check=True, timeout=60)
    # Baseline and first candidate produce identical PCM; only two decodes.
    assert len(log.read_text().splitlines()) == 2
    subprocess.run([*command, "--trials", "5", "--validation-split", "check"], check=True, timeout=60)
    assert len(log.read_text().splitlines()) == 12
    with (output / "leaderboard.csv").open() as stream:
        rows = list(csv.DictReader(stream))
    assert [row["trial"] for row in rows] == ["baseline", "0", "1", "2", "3", "4"]
    assert rows[-2]["feasible"] == "False"
    assert float(rows[-2]["max_clipping_rate"]) > 0
    assert rows[-1]["state"] == "FAIL" and "agc.gain: expected" in rows[-1]["detail"]
    best = json.loads((output / "best-pipeline.json").read_text())
    assert best["agc"]["gain"] == 2
    with (output / "validation/segments.csv").open() as stream:
        validation = list(csv.DictReader(stream))
    assert {row["wav"] for row in validation} == {"check.wav"}
    assert {int(row["words"]) for row in validation} == {4}
    report = json.loads((output / "validation/paired/run.json").read_text())
    assert report["cohort"]["scope"] == "held-out sessions"
    assert report["cohort"]["shared_speakers"] == ["speaker-a"]
    with sqlite3.connect(output / "transcripts.sqlite3") as db:
        assert db.execute("SELECT COUNT(*) FROM transcript").fetchone()[0] == 8
    with sqlite3.connect(output / "validation-transcripts.sqlite3") as db:
        assert db.execute("SELECT COUNT(*) FROM transcript").fetchone()[0] == 4

    rerun = subprocess.run([*command, "--trials", "6"], capture_output=True, text=True, timeout=60)
    assert rerun.returncode != 0 and "shortlist is frozen" in rerun.stderr
    overlap = subprocess.run([*command, "--trials", "5", "--validation-split", "tune"],
                             capture_output=True, text=True, timeout=60)
    assert overlap.returncode != 0 and "identical source PCM" in overlap.stderr


def test_validation_rejects_shared_or_unlabelled_sessions(monkeypatch):
    pytest.importorskip("optuna")
    pytest.importorskip("soundfile")
    pytest.importorskip("scipy")
    pytest.importorskip("jiwer")
    monkeypatch.syspath_prepend(str(TOOLS))
    from optimize_pipeline import validation_cohort

    def dataset(**ids):
        return None, [(1, None, ids)]

    tune = dataset(session_id="same-session", speaker_id="speaker-a")
    relabelled_clip = dataset(session_id="same-session", speaker_id="speaker-b")
    with pytest.raises(ValueError, match="share session IDs"):
        validation_cohort(tune, relabelled_clip, False)
    with pytest.raises(ValueError, match="requires session_id and speaker_id"):
        validation_cohort(tune, dataset(session_id="fresh-session"), False)
    assumed = validation_cohort(tune, relabelled_clip, True)
    assert assumed["scope"] == "internal check"
    assert assumed["shared_sessions"] == ["same-session"]

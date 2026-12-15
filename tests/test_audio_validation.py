"""Verify paired aggregation and session-level uncertainty."""

import csv
import json

import pytest

from tests.conftest import PROJ_ROOT

TOOLS = PROJ_ROOT / "tools/audio_eval"


def test_paired_metric_changes_and_bootstrap(tmp_path, monkeypatch):
    pytest.importorskip("scipy")
    pytest.importorskip("soundfile")
    pytest.importorskip("jiwer")
    monkeypatch.syspath_prepend(str(TOOLS))
    from evaluate import write_csv
    from validation_report import write_validation_report

    rows = []
    for take in range(6):
        for variant in ("baseline", "candidate"):
            candidate = variant == "candidate"
            for segment in range(2 if take == 0 else 1):
                rows.append(dict(
                    take_id=f"{take}.wav", wav=f"{take}.wav", segment_id=segment,
                    start_s=segment, end_s=segment + 1, reference="same speech",
                    session_id=f"session-{take // 2}", speaker_id="speaker",
                    variant=variant, words=10, characters=20,
                    word_errors=take if candidate else 3,
                    character_errors=2 * take if candidate else 6,
                    snr_est_db=take * 10 - (take if candidate else 0), srmr=3,
                ))
    source = tmp_path / "segments.csv"
    write_csv(source, rows)
    out = tmp_path / "report"
    write_validation_report(source, out, "baseline", draws=80, seed=2,
                            metrics=("snr_est_db", "srmr", "stoi"))
    pairs = list(csv.DictReader((out / "pairwise.csv").open()))
    assert len(pairs) == 6 and pairs[0]["segments"] == "2"
    assert pairs[0]["delta_word_errors"] == "-6"
    assert float(pairs[0]["delta_wer"]) == pytest.approx(-0.3)
    comparisons = list(csv.DictReader((out / "comparison.csv").open()))
    assert float(comparisons[0]["delta_wer"]) == pytest.approx(-6 / 70)
    coefficients = {(r["metric"], r["outcome"]): r
                    for r in csv.DictReader((out / "correlations.csv").open())}
    result = coefficients["snr_est_db", "delta_wer"]
    assert result["sessions"] == "3" and result["pairs"] == "6"
    assert float(result["spearman_rho"]) == pytest.approx(-1)
    assert float(result["ci_high"]) == pytest.approx(-1)
    assert coefficients["srmr", "delta_wer"]["status"] == "constant_metric_delta"
    assert coefficients["stoi", "delta_wer"]["status"] == "metric_unavailable"
    assert json.loads((out / "run.json").read_text())["seed"] == 2

    for row in rows:
        row["session_id"] = "only-session"
    write_csv(source, rows)
    one = tmp_path / "one-session"
    write_validation_report(source, one, "baseline", metrics=("snr_est_db",))
    result = next(csv.DictReader((one / "correlations.csv").open()))
    assert float(result["spearman_rho"]) == pytest.approx(-1)
    assert result["ci_low"] == ""

    write_csv(source, rows[:-1])
    with pytest.raises(ValueError, match="same scored segments"):
        write_validation_report(source, tmp_path / "bad", "baseline")

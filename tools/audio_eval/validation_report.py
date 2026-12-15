"""Pair benchmark outputs by recording and relate acoustic changes to STT errors."""

import argparse
import csv
import json
import math
from collections import defaultdict
from pathlib import Path
from statistics import median

import numpy as np
from scipy.stats import spearmanr

from benchmark import json_output, sha
from evaluate import normalize, write_csv
from metrics import SIGNAL_FIELDS

UNITS = ("words", "characters")
ERRORS = ("word_errors", "character_errors")
RATES = ("wer", "cer")
MIN_SESSIONS = 3


def load_scores(path, metadata):
    with path.open(newline="", encoding="utf-8-sig") as file:
        reader = csv.DictReader(file)
        required = {"variant", "wav", "reference", "start_s", "end_s", *UNITS, *ERRORS}
        if not required.issubset(reader.fieldnames or ()):
            raise ValueError(f"{path}: expected a benchmark segments.csv with reference counts")
        for row in reader:
            row["take_id"] = row.get("take_id") or row["wav"]
            annotation = metadata.get(row["take_id"], {})
            for field in ("session_id", "speaker_id"):
                old = (row.get(field) or "").strip()
                supplied = annotation.get(field, old)
                if not isinstance(supplied, str) or (field in annotation and not supplied.strip()):
                    raise ValueError(f"{row['take_id']}: invalid {field}")
                if old and old != supplied.strip():
                    raise ValueError(f"{row['take_id']}: {field} disagrees with benchmark output")
                row[field] = supplied.strip()
            yield row


def index_scores(rows):
    variants = defaultdict(dict)
    for row in rows:
        if not normalize(row["reference"]):
            continue
        take = row["take_id"], row.get("sha256", "")
        identity = (take, row.get("segment_id"), float(row["start_s"]), float(row["end_s"]))
        if identity in variants[row["variant"]]:
            raise ValueError(f"duplicate segment for {row['variant']}: {identity}")
        for key in (*UNITS, *ERRORS):
            if not row[key]:
                raise ValueError(f"missing STT scores for {row['variant']} on {row['take_id']}")
            row[key] = int(row[key])
            if row[key] < (1 if key in UNITS else 0):
                raise ValueError(f"invalid {key} for {row['variant']} on {row['take_id']}")
        variants[row["variant"]][identity] = row
    return variants


def metric_value(row, metric):
    field = row.get(metric)
    if not field or field.upper() in {"N/A", "NA"}:
        return None
    value = float(field)
    return value if math.isfinite(value) else None


def compare_takes(baseline, candidate, name, metrics):
    if baseline.keys() != candidate.keys():
        raise ValueError(f"{name}: candidate and baseline must contain the same scored segments")
    takes = defaultdict(list)
    for key, original in baseline.items():
        changed = candidate[key]
        for field in ("reference", "session_id", "speaker_id", *UNITS):
            if original[field] != changed[field]:
                raise ValueError(f"{name}: mismatched {field} for {key}")
        takes[key[0]].append((original, changed))
    for (take, digest), segments in sorted(takes.items()):
        first = segments[0][0]
        if any((ref["session_id"], ref["speaker_id"]) != (first["session_id"], first["speaker_id"])
               for ref, _ in segments):
            raise ValueError(f"{take}: inconsistent recording metadata across segments")
        row = dict(candidate=name, take_id=take, sha256=digest, session_id=first["session_id"],
                   speaker_id=first["speaker_id"], segments=len(segments))
        for count, errors, rate in zip(UNITS, ERRORS, RATES):
            row[count] = sum(ref[count] for ref, _ in segments)
            row[f"baseline_{errors}"] = sum(ref[errors] for ref, _ in segments)
            row[f"candidate_{errors}"] = sum(cand[errors] for _, cand in segments)
            row[f"delta_{errors}"] = row[f"candidate_{errors}"] - row[f"baseline_{errors}"]
            row[f"delta_{rate}"] = row[f"delta_{errors}"] / row[count]
        for metric in metrics:
            pairs = [(metric_value(ref, metric), metric_value(cand, metric)) for ref, cand in segments]
            changes = [new - old for old, new in pairs if old is not None and new is not None]
            row[f"delta_{metric}"] = median(changes) if changes else None
        yield row


def bootstrap_by_session(rows, statistic, draws, seed):
    groups = defaultdict(list)
    for row in rows:
        groups[row["session_id"]].append(row)
    clusters = list(groups.values())
    if "" in groups or len(clusters) < MIN_SESSIONS or not draws:
        return None, None, 0
    rng = np.random.default_rng(seed)
    estimates = []
    for selection in rng.integers(len(clusters), size=(draws, len(clusters))):
        sample = [row for index in selection for row in clusters[index]]
        value = statistic(sample)
        if value is not None:
            estimates.append(value)
    if len(estimates) * 2 < draws:
        return None, None, len(estimates)
    low, high = np.percentile(estimates, [2.5, 97.5])
    return float(low), float(high), len(estimates)


def pooled(rows, field, units):
    return sum(row[field] for row in rows) / sum(row[units] for row in rows)


def comparison(rows, name, draws, seed):
    result = dict(candidate=name, takes=len(rows), sessions=len({r["session_id"] for r in rows if r["session_id"]}),
                  gained=sum(r["delta_word_errors"] < 0 for r in rows),
                  tied=sum(r["delta_word_errors"] == 0 for r in rows),
                  lost=sum(r["delta_word_errors"] > 0 for r in rows))
    for units, errors, rate in zip(UNITS, ERRORS, RATES):
        for side in ("baseline", "candidate", "delta"):
            result[f"{side}_{rate}"] = pooled(rows, f"{side}_{errors}", units)
        low, high, _ = bootstrap_by_session(
            rows, lambda sample: pooled(sample, f"delta_{errors}", units), draws, seed)
        result[f"delta_{rate}_ci_low"], result[f"delta_{rate}_ci_high"] = low, high
    return result


def correlation(rows, metric, outcome, draws, seed):
    field = f"delta_{metric}"
    usable = [row for row in rows if row[field] is not None]
    sessions = {row["session_id"] for row in usable if row["session_id"]}

    def rho(observations):
        x = [r[field] for r in observations]
        y = [r[outcome] for r in observations]
        if len(set(x)) < 2 or len(set(y)) < 2:
            return None
        value = float(spearmanr(x, y).statistic)
        return value if math.isfinite(value) else None

    if not usable:
        status = "metric_unavailable"
    elif len(usable) < 3:
        status = "too_few_pairs"
    elif len({row[field] for row in usable}) < 2:
        status = "constant_metric_delta"
    elif len({row[outcome] for row in usable}) < 2:
        status = "constant_error_delta"
    else:
        status = "ok"
    estimate = rho(usable) if status == "ok" else None
    low, high, valid = bootstrap_by_session(usable, rho, draws, seed) if estimate is not None else (None, None, 0)
    return dict(metric=metric, outcome=outcome, pairs=len(usable), total_pairs=len(rows),
                takes=len({(r["take_id"], r["sha256"]) for r in usable}), sessions=len(sessions),
                spearman_rho=estimate, ci_low=low, ci_high=high, bootstrap_valid=valid, status=status)


def markdown(out, baseline, comparisons, correlations, cohort, draws):
    def value(number, scale=1):
        return "N/A" if number is None else f"{scale * number:.2f}"

    def interval(low, high, scale=1):
        return "N/A" if low is None else f"{value(low, scale)} to {value(high, scale)}"

    lines = ["# Paired audio and STT report", "", f"Baseline: `{baseline}`.",
             f"Scope: **{cohort['scope']}**."]
    if cohort.get("shared_speakers"):
        lines.append(f"Tuning and validation share {len(cohort['shared_speakers'])} labelled speaker(s).")
    lines += ["",
             "| Candidate | Takes (better/tied/worse) | WER baseline → candidate | Δ WER pp (95% interval) | CER baseline → candidate | Δ CER pp (95% interval) |",
             "|---|---:|---:|---:|---:|---:|"]
    for row in comparisons:
        rates = []
        for rate in RATES:
            rates.extend((f"{value(row[f'baseline_{rate}'], 100)}% → {value(row[f'candidate_{rate}'], 100)}%",
                          f"{value(row[f'delta_{rate}'], 100)} "
                          f"({interval(row[f'delta_{rate}_ci_low'], row[f'delta_{rate}_ci_high'], 100)})"))
        lines.append(f"| {row['candidate']} | {row['takes']} ({row['gained']}/{row['tied']}/{row['lost']}) | "
                     + " | ".join(rates) + " |")
    lines += ["", "## Correlation of paired changes", "",
              "Δ is candidate minus baseline. Negative ρ means larger metric values tended to accompany "
              "fewer errors. An association on these recordings is not evidence that the metric caused an improvement.",
              "", "| Metric | Outcome | Pairs | Takes | Sessions | Spearman ρ | 95% interval | Status |",
              "|---|---|---:|---:|---:|---:|---:|---|"]
    for row in correlations:
        lines.append(f"| {row['metric']} | {row['outcome']} | {row['pairs']}/{row['total_pairs']} | "
                     f"{row['takes']} | {row['sessions']} | {value(row['spearman_rho'])} | "
                     f"{interval(row['ci_low'], row['ci_high'])} | {row['status']} |")
    lines += ["", f"Intervals use {draws} session-cluster bootstrap draws when session IDs are complete "
              f"and at least {MIN_SESSIONS} sessions contribute. N/A means no usable estimate or interval. "
              "Multiple candidates on the same take are correlated observations, not independent samples."]
    (out / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_validation_report(source, out, baseline, *, measurements=None, candidates=None,
                            metrics=SIGNAL_FIELDS, draws=1000, seed=42, cohort=None):
    metadata = json.loads(measurements.read_text(encoding="utf-8")) if measurements else {}
    indexed = index_scores(load_scores(source, metadata))
    if baseline not in indexed:
        raise ValueError(f"no scored segments for baseline {baseline!r}")
    names = candidates or [name for name in indexed if name != baseline]
    if not names or baseline in names or len(set(names)) != len(names) or set(names) - indexed.keys():
        raise ValueError("choose at least one distinct scored candidate other than the baseline")
    pairs, comparisons = [], []
    for name in names:
        rows = list(compare_takes(indexed[baseline], indexed[name], name, metrics))
        pairs.extend(rows)
        comparisons.append(comparison(rows, name, draws, seed))
    correlations = [correlation(pairs, metric, f"delta_{outcome}", draws, seed)
                    for metric in metrics for outcome in RATES]
    cohort = cohort or {"scope": "descriptive; independence not verified"}
    out.mkdir(parents=True, exist_ok=False)
    write_csv(out / "pairwise.csv", pairs)
    write_csv(out / "comparison.csv", comparisons)
    write_csv(out / "correlations.csv", correlations)
    markdown(out, baseline, comparisons, correlations, cohort, draws)
    json_output(out / "run.json", dict(
        source=str(source.resolve()), source_sha256=sha(source), baseline=baseline, candidates=names,
        metrics=list(metrics), bootstrap_draws=draws, seed=seed, cohort=cohort,
        measurements_sha256=sha(measurements) if measurements else None, tool_sha256=sha(Path(__file__)),
    ))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("segments", type=Path, help="benchmark segments.csv with baseline and candidates")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--baseline", default="baseline")
    parser.add_argument("--candidate", action="append", help="limit to a named candidate (repeatable)")
    parser.add_argument("--measurements", type=Path, help="session/speaker annotations for older CSVs")
    parser.add_argument("--bootstrap", type=int, default=1000)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    if args.bootstrap < 0 or args.seed < 0:
        parser.error("bootstrap draws and seed must be nonnegative")
    try:
        write_validation_report(args.segments, args.out, args.baseline, candidates=args.candidate,
                                measurements=args.measurements, draws=args.bootstrap, seed=args.seed)
    except (OSError, KeyError, ValueError, TypeError) as error:
        parser.exit(1, f"validation report failed: {error}\n")


if __name__ == "__main__":
    main()

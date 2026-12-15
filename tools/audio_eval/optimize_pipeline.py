"""Resume a conditional grid or TPE search against labelled Satellite1 audio."""

import argparse
import fcntl
import hashlib
import json
import math
import sqlite3
import subprocess
from concurrent.futures import Future
from dataclasses import dataclass
from importlib.metadata import version
from pathlib import Path
from threading import Lock
from types import SimpleNamespace

import optuna
import soundfile as sf
from optuna.trial import TrialState

from benchmark import json_output, run_benchmark, select_takes, sha, write_csv
from evaluate import RATE
from modular import PipelineConfigurationError, resolve_pipeline
from search_space import SearchSpace
from validation_report import write_validation_report


class TranscriptStore:
    """Persist each independent decode and share in-flight requests across takes."""

    def __init__(self, path):
        self.path = path
        self.lock = Lock()
        self.inflight = {}
        self.execute("CREATE TABLE IF NOT EXISTS transcript "
                     "(pcm TEXT, repeat INTEGER, text TEXT NOT NULL, PRIMARY KEY (pcm, repeat))")

    def execute(self, query, parameters=()):
        db = sqlite3.connect(self.path, timeout=30)
        try:
            with db:
                return db.execute(query, parameters).fetchone()
        finally:
            db.close()

    def get(self, pcm, repeat, decode):
        key = (pcm, repeat)
        with self.lock:
            future = self.inflight.get(key)
            if future is None:
                future = self.inflight[key] = Future()
                owner = True
            else:
                owner = False
        if not owner:
            return future.result()
        try:
            row = self.execute("SELECT text FROM transcript WHERE pcm=? AND repeat=?", key)
            if row is None:
                text = decode()
                self.execute("INSERT INTO transcript VALUES (?, ?, ?)", (*key, text))
            else:
                text = row[0]
            future.set_result(text)
            return text
        except BaseException as error:
            future.set_exception(error)
            raise
        finally:
            with self.lock:
                del self.inflight[key]


def nominal_delay(pipeline):
    """Direct-path PCM delay, not frame scheduling or end-to-end latency."""
    enabled = set(pipeline["options"])
    echo = "aec.enabled=1" in enabled
    if pipeline["filter"] or (echo and Path(pipeline["runner"]).name != "fixed_delay_replay"):
        return None
    routing = max((delay for lane in pipeline["microphones"] for _, weight, delay in lane if weight),
                  default=0)
    samples = (32 * echo + 632 * ("ic.enabled=1" in enabled) + 272 * ("ns.enabled=1" in enabled))
    return (samples + routing) * 1000 / RATE


@dataclass(frozen=True)
class Limits:
    max_clipping_rate: float = 0.001
    max_nominal_delay_ms: float | None = None

    def __post_init__(self):
        rate = self.max_clipping_rate
        delay = self.max_nominal_delay_ms
        if type(rate) not in (int, float) or not 0 <= rate <= 1:
            raise ValueError("max_clipping_rate must be between 0 and 1")
        if delay is not None and (type(delay) not in (int, float) or not math.isfinite(delay) or delay < 0):
            raise ValueError("max_nominal_delay_ms must be nonnegative and finite")

    def violations(self, clipping, delay):
        # Optuna constraints use positive values for violations.
        delay_limit = self.max_nominal_delay_ms
        late = 0 if delay_limit is None else 1 if delay is None else delay - delay_limit
        return clipping - self.max_clipping_rate, late


def fresh_path(root, name):
    path = root / name
    index = 0
    while path.exists():
        index += 1
        path = root / f"{name}-{index}"
    return path


def evaluate_pipelines(args, path, candidates, dataset, limits):
    kwargs = dict(vars(args), out=path, config=None, variants=None,
                  baseline="baseline" if "baseline" in candidates else None,
                  runner_root=Path.cwd(), match_dbfs=None)
    variants = {name: {"pipeline": config, "runner_directory": str(args.runner_dir)}
                for name, config in candidates.items()}
    config = {"variants": variants}
    rows, summary = run_benchmark(SimpleNamespace(**kwargs), config, dataset)
    json_output(path / "pipeline.json", config)
    scores = {}
    for row in summary:
        name = row["variant"]
        if row["wer"] is None:
            raise ValueError("the dataset must contain a normalized spoken reference")
        clipping = max(r["clipping_rate"] for r in rows if r["variant"] == name)
        delay = nominal_delay(resolve_pipeline(candidates[name], args.runner_dir))
        constraints = limits.violations(clipping, delay)
        scores[name] = dict(
            wer=row["wer"], cer=row["cer"], word_errors=row["word_errors"], words=row["words"],
            max_clipping_rate=clipping, nominal_delay_ms=delay,
            feasible=all(v <= 0 for v in constraints), constraints=list(constraints), output=path.name,
        )
    json_output(path / "scores.json", scores)
    return scores


def fingerprint(args, dataset):
    _, items = dataset
    files = ("optimize_pipeline.py", "search_space.py", "benchmark.py", "modular.py",
             "evaluate.py", "metrics.py", "validation_report.py")
    return dict(
        config=sha(args.search), manifest=sha(args.manifest),
        measurements=sha(args.measurements) if args.measurements else None,
        inputs={str(wav): take["sha256"] for _, (wav, _), take in items},
        split=args.split, sampler=args.sampler, seed=args.seed, startup_trials=args.startup_trials,
        packages={name: version(name) for name in ("optuna", "numpy", "scipy", "soundfile", "jiwer", "wyoming")},
        repeats=args.repeats, srmr=args.srmr,
        stt=dict(wyoming=args.wyoming, model=args.model, language=args.language,
                 revision=args.stt_revision, executable=sha(args.stt_exec) if args.stt_exec else None),
        runners={p.name: sha(p) for p in sorted(args.runner_dir.glob("*_replay")) if p.is_file()},
        tools={name: sha(Path(__file__).with_name(name)) for name in files},
    )


def constraints(trial):
    return trial.user_attrs["score"]["constraints"]


def sampler_for(args, number):
    # Derive a per-trial seed so reopening a study does not restart TPE's RNG.
    seed = (args.seed + number) % 2**32
    if args.sampler == "tpe":
        return optuna.samplers.TPESampler(seed=seed, n_startup_trials=args.startup_trials,
                                         constraints_func=constraints)
    return optuna.samplers.RandomSampler(seed=seed)


def run_trial(args, study, space, dataset, limits, point=None):
    if point is not None:
        study.enqueue_trial(point, user_attrs={"grid_point": point})
    study.sampler = sampler_for(args, len(study.get_trials(deepcopy=False)))
    trial = study.ask()
    try:
        pipeline = space.pipeline(trial)
        trial.set_user_attr("pipeline", pipeline)
        path = args.out / f"trial-{trial.number:05d}"
        try:
            resolve_pipeline(pipeline, args.runner_dir)
        except ValueError as error:
            trial.set_user_attr("invalid", str(error))
            study.tell(trial, state=TrialState.FAIL)
            return
        try:
            score = evaluate_pipelines(args, path, {"candidate": pipeline}, dataset, limits)["candidate"]
        except PipelineConfigurationError as error:
            trial.set_user_attr("invalid", str(error))
            study.tell(trial, state=TrialState.FAIL)
            return
        trial.set_user_attr("score", score)
        study.tell(trial, score["wer"])
    except BaseException:
        study.tell(trial, state=TrialState.FAIL, skip_if_finished=True)
        raise


def tune(args, study, space, dataset, limits):
    # A previous process may have stopped before telling Optuna its score.
    for trial in study.get_trials(deepcopy=False, states=(TrialState.RUNNING,)):
        study.tell(trial.number, state=TrialState.FAIL)
    trials = study.get_trials(deepcopy=False)
    remaining = args.trials - sum(t.state.is_finished() for t in trials)
    if remaining <= 0:
        return
    if study.user_attrs.get("finalists") is not None:
        raise ValueError("the shortlist is frozen for validation; start a new study to tune further")
    if args.sampler == "grid":
        seen = [t.user_attrs["grid_point"] for t in trials if t.state.is_finished()
                and "grid_point" in t.user_attrs]
        # A crash can leave an enqueued point waiting to start.
        for pending in study.get_trials(deepcopy=False, states=(TrialState.WAITING,)):
            if remaining <= 0:
                return
            run_trial(args, study, space, dataset, limits)
            seen.append(pending.user_attrs["grid_point"])
            remaining -= 1
        for point in space.grid():
            if remaining <= 0:
                break
            if point not in seen:
                run_trial(args, study, space, dataset, limits, point=point)
                remaining -= 1
    else:
        for _ in range(remaining):
            run_trial(args, study, space, dataset, limits)


def rankings(study, baseline, directory):
    trials = study.get_trials(deepcopy=False)
    feasible = [t for t in trials if t.state == TrialState.COMPLETE and t.user_attrs["score"]["feasible"]]
    feasible.sort(key=lambda t: (t.value, t.user_attrs["score"]["cer"], t.number))
    order = {trial.number: index for index, trial in enumerate(feasible, 1)}
    fields = (*baseline.keys(), "detail")
    rows = [dict(trial="baseline", rank=None, state="BASELINE", **baseline, detail=None)]
    for trial in trials:
        score = trial.user_attrs.get("score", {})
        values = {key: score.get(key) for key in fields}
        values["detail"] = trial.user_attrs.get("invalid")
        rows.append(dict(trial=trial.number, rank=order.get(trial.number), state=trial.state.name, **values))
    write_csv(directory / "leaderboard.csv", rows)
    return feasible


def validate(args, study, space, ranked, limits, validation_args, dataset, cohort):
    if "finalists" not in study.user_attrs:
        selected = []
        seen = [resolve_pipeline(space.baseline, args.runner_dir)]
        for trial in ranked:
            pipeline = resolve_pipeline(trial.user_attrs["pipeline"], args.runner_dir)
            if pipeline not in seen:
                seen.append(pipeline)
                selected.append(trial.number)
                if len(selected) == args.finalists:
                    break
        if not selected:
            raise ValueError("no feasible, distinct finalist to validate")
        study.set_user_attr("finalists", selected)
    selected = study.user_attrs["finalists"]
    key = dict(manifest=sha(validation_args.manifest), split=validation_args.split,
               measurements=sha(validation_args.measurements) if validation_args.measurements else None,
               inputs={str(wav): take["sha256"] for _, (wav, _), take in dataset[1]}, cohort=cohort)
    if study.user_attrs.get("validation_identity", key) != key:
        raise ValueError("the study is already bound to another validation dataset")
    study.set_user_attr("validation_identity", key)
    if "validation" in study.user_attrs:
        print(f"Validation already complete: {args.out / study.user_attrs['validation'] / 'summary.csv'}")
        return
    candidates = {"baseline": space.baseline}
    for trial in ranked:
        if trial.number in selected:
            candidates[f"trial-{trial.number:05d}"] = trial.user_attrs["pipeline"]
    path = fresh_path(args.out, "validation")
    evaluate_pipelines(validation_args, path, candidates, dataset, limits)
    write_validation_report(path / "segments.csv", path / "paired", "baseline",
                            seed=args.seed % (2**32), cohort=cohort)
    study.set_user_attr("validation", path.name)
    print(f"Validation: {path / 'paired/report.md'}")


def audio_hash(path):
    """Compare decoded raw PCM as well as file hashes; headers may differ."""
    digest = hashlib.sha256()
    with sf.SoundFile(path) as audio:
        digest.update(f"{audio.samplerate}:{audio.channels}:".encode())
        for block in audio.blocks(blocksize=8192, dtype="int32"):
            digest.update(block.astype("<i4", copy=False).tobytes())
    return digest.hexdigest()


def validation_cohort(tune, validation, allow_internal):
    def groups(dataset, key):
        return {take.get(key) for _, _, take in dataset[1]}

    tune_sessions, validation_sessions = (groups(data, "session_id") for data in (tune, validation))
    tune_speakers, validation_speakers = (groups(data, "speaker_id") for data in (tune, validation))
    missing = any(None in values for values in
                  (tune_sessions, validation_sessions, tune_speakers, validation_speakers))
    overlap = (tune_sessions & validation_sessions) - {None}
    if not allow_internal:
        if missing:
            raise ValueError("independent validation requires session_id and speaker_id for every take")
        if overlap:
            raise ValueError(f"tuning and validation share session IDs: {', '.join(sorted(overlap))}")
    return dict(
        scope="internal check" if allow_internal else "held-out sessions",
        tuning_sessions=sorted(tune_sessions - {None}),
        validation_sessions=sorted(validation_sessions - {None}),
        shared_sessions=sorted(overlap),
        shared_speakers=sorted((tune_speakers & validation_speakers) - {None}),
        incomplete_metadata=missing,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path, help="tuning label manifest")
    parser.add_argument("--measurements", type=Path)
    parser.add_argument("--split")
    parser.add_argument("--search", type=Path, required=True, help="conditional search-space JSON")
    parser.add_argument("--runner-dir", type=Path, default=Path("build/audio-eval"))
    parser.add_argument("--out", type=Path, required=True, help="study directory; reuse to resume")
    parser.add_argument("--sampler", choices=("grid", "tpe"), default="grid")
    parser.add_argument("--trials", type=int, default=24, help="total trial budget, excluding baseline")
    parser.add_argument("--startup-trials", type=int, default=10, help="random trials before TPE")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--jobs", type=int, default=1, help="parallel recordings within one trial")
    parser.add_argument("--repeats", type=int, default=1, help="independent STT decodes per unique PCM")
    parser.add_argument("--srmr", action="store_true")
    parser.add_argument("--language", default="de")
    parser.add_argument("--model")
    parser.add_argument("--stt-revision", help="record the server/model build identifier, if known")
    backend = parser.add_mutually_exclusive_group(required=True)
    backend.add_argument("--wyoming")
    backend.add_argument("--stt-exec", type=Path)
    parser.add_argument("--validation-manifest", type=Path)
    parser.add_argument("--validation-measurements", type=Path)
    parser.add_argument("--validation-split", help="use a disjoint split, optionally in the same manifest")
    parser.add_argument("--allow-internal-check", action="store_true",
                        help="allow missing/shared session metadata; label results as an internal check")
    parser.add_argument("--finalists", type=int, default=1)
    args = parser.parse_args()
    if min(args.trials, args.jobs, args.repeats, args.finalists) < 1 or args.startup_trials < 0:
        parser.error("trial budget, jobs, repeats and finalists must be positive; startup trials may be zero")
    try:
        args.runner_dir = args.runner_dir.resolve(strict=True)
        config = json.loads(args.search.read_text(encoding="utf-8"))
        if not isinstance(config, dict):
            raise ValueError("search space must be a JSON object")
        space = SearchSpace(config, args.sampler)
        limits = Limits(**config.get("constraints", {}))
        dataset = select_takes(args)
        if not any(seg.spoken for _, (_, segments), _ in dataset[1] for seg in segments):
            raise ValueError("tuning dataset has no spoken references")
        validation = None
        if args.validation_manifest or args.validation_split or args.validation_measurements:
            validation_args = SimpleNamespace(**dict(vars(args), manifest=args.validation_manifest or args.manifest,
                measurements=args.validation_measurements or (args.measurements if not args.validation_manifest else None),
                split=args.validation_split))
            validation = select_takes(validation_args)
            tune_hashes = {audio_hash(wav) for _, (wav, _), _ in dataset[1]}
            if any(audio_hash(wav) in tune_hashes for _, (wav, _), _ in validation[1]):
                raise ValueError("tuning and validation contain identical source PCM")
            if not any(seg.spoken for _, (_, segments), _ in validation[1] for seg in segments):
                raise ValueError("validation dataset has no spoken references")
            cohort = validation_cohort(dataset, validation, args.allow_internal_check)
        identity = fingerprint(args, dataset)
        args.out.mkdir(parents=True, exist_ok=True)
        with (args.out / ".study.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            study = optuna.create_study(
                study_name="satellite1", storage=f"sqlite:///{args.out.resolve() / 'study.sqlite3'}",
                sampler=sampler_for(args, 0), direction="minimize", load_if_exists=True)
            if study.user_attrs.get("identity", identity) != identity:
                raise ValueError("study settings, input audio, recognizer, or runner changed; use a new --out")
            study.set_user_attr("identity", identity)
            json_output(args.out / "study.json", identity)
            args.transcript_store = TranscriptStore(args.out / "transcripts.sqlite3")
            baseline = study.user_attrs.get("baseline")
            if baseline is None:
                path = fresh_path(args.out, "baseline")
                baseline = evaluate_pipelines(args, path, {"baseline": space.baseline}, dataset, limits)["baseline"]
                study.set_user_attr("baseline", baseline)
            try:
                tune(args, study, space, dataset, limits)
            finally:
                ranked = rankings(study, baseline, args.out)
            if ranked:
                best = ranked[0]
                json_output(args.out / "best-pipeline.json", best.user_attrs["pipeline"])
                score = best.user_attrs["score"]
                print(f"Best feasible trial {best.number}: WER {score['wer']:.2%}, CER {score['cer']:.2%}; "
                      f"baseline WER {baseline['wer']:.2%}")
            else:
                print("No feasible trials; see leaderboard.csv")
            if validation is not None:
                validation_args.transcript_store = TranscriptStore(args.out / "validation-transcripts.sqlite3")
                validate(args, study, space, ranked, limits, validation_args, validation, cohort)
    except (OSError, KeyError, TypeError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        parser.exit(1, f"optimization failed: {error}\n")


if __name__ == "__main__":
    main()

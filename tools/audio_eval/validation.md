# Validate a Satellite1 replay pipeline

The paired report compares complete pipelines on the same recordings. It
uses the benchmark's existing STT transcriptions and metrics; generating the
report does not call Whisper again.

```sh
python tools/audio_eval/validation_report.py \
  build/recordings/benchmark-baseline/segments.csv \
  --measurements tools/audio_eval/experiments/far-field-windows.json \
  --baseline baseline --candidate ns --candidate referenceless \
  --out build/recordings/paired-baseline
```

Omit `--candidate` to compare every pipeline in the file against the
baseline. New benchmark CSVs carry the session and speaker IDs when provided;
`--measurements` can add them to older exports. The report rejects mismatched
references, reference counts or incomplete pairs. An empty STT transcript is
a scored deletion, whereas a missing STT evaluation cannot be compared.

## What the report tells you

- `pairwise.csv`: one comparison per candidate and recording. Word and
  character errors are pooled over the recording's paired utterances. Each
  acoustic change is the median candidate-minus-baseline difference across
  utterances with that metric available on both sides.
- `comparison.csv`: pooled WER and CER across the common reference units,
  percentage-point changes (stored as fractions in CSV), and counts of
  recordings improved, tied or worsened by word errors.
- `correlations.csv`: Spearman ρ between acoustic changes and WER or CER
  changes, with usable-pair, distinct-take and session counts. N/A means no
  valid estimate, for example when a metric needs a missing reference or has
  no variation. Negative ρ means that a positive change in the metric tended
  to accompany fewer errors. A positive change is not desirable for every
  metric; clipping is one counterexample.
- `report.md` and `run.json`: a compact report and the input/settings hashes.

The report uses a paired session bootstrap for 95% percentile intervals
when at least three sessions contribute and all contributing pairs have
session IDs. It resamples whole sessions, preserving takes, candidates and
STT repeats within each draw. Intervals based on a few sessions will still
be imprecise. The original nine takes are grouped as one session, so their
correlations are **descriptive only**, with no interval. For a useful metric
check, freeze a small, deliberately diverse diagnostic panel before opening
the holdout (for example stage bypasses and two gain settings). A panel of
almost identical finalists may not vary enough to evaluate the metrics.

## Collect and evaluate a holdout

Use the [normal label manifest](README.md#label-replay-compare). The same
measurements JSON that holds speech and background windows can declare:

```json
{
  "session-02/timer-4m-01.wav": {
    "split": "check",
    "session_id": "quiet-room-session-02",
    "speaker_id": "speaker-b",
    "speech": [[1.2, 4.5]],
    "background": [[0.2, 1.0], [5.0, 6.0]]
  }
}
```

Use pseudonyms consistently across manifests. Keep every cut or channel
export of a recording session under the same `session_id`. Record fresh
commands, including several utterances from the target distance, ideally with
another speaker. A new session with the same speaker tests session
generalization; it does not test an unseen speaker.

Run the [optimizer's validation mode](optimization.md#validate-after-tuning)
after choosing the tuning budget and finalists. It rejects identical source
PCM and overlapping session IDs, requires both IDs on each take, records
speaker overlap, and freezes the candidate list before scoring. Held-out
audio gets fresh recognizer requests; use the same `--repeats` for both
phases. It writes the report under `validation/paired/`. The explicitly
opted-in internal-check mode still rejects duplicate PCM and labels results
as internal; it does not establish independent validation.

## Compare beamforming at longer distances

The [frozen far-field panel](experiments/far-field-holdout.json) compares the
released 1× East/West pipeline with **four-mic automatic pair selection**
and **four-mic beamforming**, using the same pinned `develop` host snapshot
and 1× input gain throughout. Pair selection helps show whether an effect
comes from having more mic pairs to choose from or from steering a beam.

Use the fresh holdout for this comparison. Record the same command list
at 1 m and 4 m facing the device, plus from the doorway. Label those groups
`front-1m`, `front-4m`, and `doorway` in the measurements JSON `split` field,
give the new session its own ID, and score each group separately. Otherwise
a gain at 4 m could be hidden by pooling it with easier near-field takes.
Start at native levels; for a second pass add `--match-dbfs -26` and use a
different output directory.

For a first session, read these five German prompts twice in each position:

1. Stell einen Timer auf fünfzehn Minuten.
2. Schalte das Licht im Schlafzimmer ein.
3. Dimme das Licht im Wohnzimmer auf dreißig Prozent.
4. Wie viel Grad sind es im Schlafzimmer?
5. Brich den Timer ab.

Leave a short pause before and after each prompt and keep the speaking
direction consistent within each group. Record the four raw microphones
together so every pipeline gets the same utterance. Use the actual spoken
wording in the labels; omit the wake word in this offline STT comparison.
Measure wake word and command execution separately on the device.

```sh
python tools/audio_eval/benchmark.py recordings/fresh-labels.csv \
  --measurements recordings/fresh-windows.json --split front-4m \
  --config tools/audio_eval/experiments/far-field-holdout.json \
  --variants baseline four-mic-pair-selection four-mic-beamforming \
  --baseline baseline --wyoming tcp://poseidon:10300 \
  --model TheTobyB/whisper-large-v3-turbo-german-ct2 \
  --out build/recordings/fresh-front-4m
```

The panel also retains the no-IC grid candidate. To check that candidate
without changing library versions relative to its baseline, run
`--variants modular-baseline modular-no-ic --baseline modular-baseline`
separately. The **current-branch** modular replay and the `develop` firmware
companion are not assumed to be bit-equivalent.

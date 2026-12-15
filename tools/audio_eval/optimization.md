# Optimize a Satellite1 replay pipeline

The optimizer runs [modular host pipelines](modular.md) through the existing
[benchmark](benchmark.md). It never modifies or flashes firmware. Install
`tools/audio_eval/requirements_optimize.txt` and build the host replays first.

## Run a search

The [quiet-room example](experiments/quiet-room-search.json) contains 24
conditional grid points: IC and NS on/off, then ASR AGC or one of five fixed
gains. Both the baseline and trials use the 1× host replay with the fixed
East/West pair. AEC is held constant because the example recordings contain
no speaker playback to optimize against.

```sh
python tools/audio_eval/optimize_pipeline.py build/recordings/sat1-samples/eval-labels.csv \
  --measurements tools/audio_eval/experiments/far-field-windows.json --split tune \
  --search tools/audio_eval/experiments/quiet-room-search.json \
  --sampler grid --trials 24 --jobs 3 --repeats 2 \
  --wyoming tcp://poseidon:10300 --model TheTobyB/whisper-large-v3-turbo-german-ct2 \
  --out build/recordings/optuna-quiet-grid
```

`--trials` is the **total** search budget, excluding the baseline. You can
start with a smaller budget and resume with the same command and a larger
number. Invalid configurations are logged as failed trials and count toward
the budget. One optimizer owns the study at a time; `--jobs` parallelizes
recordings within a trial. Benchmark artifacts are kept for each trial, so
allow disk space for per-segment PCM WAVs. `--stt-exec` accepts the same local
transcription adapter as the benchmark.

For TPE, switch to `--sampler tpe --startup-trials 10` and use a **new**
output directory. Optuna tries random configurations during startup, then
uses the measured WER and feasibility of completed trials to propose the
next configuration. There is no early performance pruning. A single seed
and sequential trials fix the proposal order for a given history; STT
responses can still vary. Use `--stt-revision` to bind the study to a known
recognizer build when its name alone is not sufficient.

### Search-space JSON

- `baseline` is the reference [pipeline object](modular.md). `base_pipeline`
  is the starting object for trials; it defaults to `baseline`.
- `parameters` is an ordered list. Set `path` to a dotted pipeline field,
  such as `agc.gain`. Use `choices` for categorical values, `int: [low, high]`
  for integer bounds, or `float: [low, high]` for numeric bounds. Numeric
  parameters can set `step` or `log` and need explicit `grid` values in grid
  mode. Write tunable stages as objects (`{"enabled": false}`) rather than
  shorthand booleans so they can be overridden.
- `when` is optional and maps an earlier parameter or a fixed base field to
  a list of allowed values. All its conditions must match. Inactive
  parameters are neither sampled nor expanded in the grid.
- `constraints` can set `max_clipping_rate` (maximum per-segment PCM32 rail
  fraction, default `0.001`). Optional `max_nominal_delay_ms` limits the
  fixed path's direct PCM delay: microphone tap delay plus 32 samples for
  AEC, 632 for IC and 272 for NS when enabled. This does **not** include
  frame scheduling, transport or hardware processing time. ADEC or an
  enabled output filter has no single supported delay estimate and is
  ineligible when this limit is set.

### Results and resuming

- `study.sqlite3` retains the Optuna trials and their metadata.
- `leaderboard.csv` ranks feasible completed trials by **pooled WER, then
  pooled CER**; acoustic metrics are diagnostics, not the optimization target.
  The baseline remains visible for comparison even if it exceeds a limit.
- `best-pipeline.json` is the highest-ranked feasible candidate, ready for
  the standalone renderer. Check the baseline before calling the candidate
  an improvement. The per-trial folders hold their configuration, hashes,
  PCM clips, per-segment scores and Markdown/CSV summaries.
- `transcripts.sqlite3` caches each exact PCM16 hash and repeat number.
  With `--repeats 2` the first occurrence sends two separate decode requests
  and pools both sets of errors; later occurrences reuse those results.
  To collect new independent draws or change the model, use a fresh study
  directory. Do not copy the transcript cache between studies.
- Resume verifies the tuning labels, selected input WAVs, search space,
  recognizer settings and replay binaries. A configuration or input change
  requires a new output directory. An interrupted running trial is recorded
  as failed; existing reports are preserved.

## Validate after tuning

Repeat the search command with the **same budget and output directory**, plus
`--validation-manifest path/to/independent-labels.csv` and
`--validation-measurements` for that manifest's session and speaker IDs.
For partitioned data you can instead add `--validation-split check` to use the
same manifest and measurement file. `--finalists` sets how many distinct
feasible trials to check (default 1). The tuner checks for overlapping raw
PCM and session IDs and freezes the shortlist before scoring it alongside
the baseline. It uses a separate validation transcript cache even if a
rendered clip happens to match one from tuning. That study cannot be
extended after the holdout is used. See [the paired validation
report](validation.md) for metadata format and output.

The nine existing takes are a smoke-test dataset from one speaker and room,
and their split is **not** independent evidence. To exercise the workflow on
these takes, explicitly add `--allow-internal-check`. For deployment, collect
a fresh session and confirm actual wake-word and command success in addition
to offline WER/CER.

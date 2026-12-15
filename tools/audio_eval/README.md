# Compare Satellite1 recordings offline

For multi-variant experiments, signal diagnostics, WER/CER, grid searches and
per-take plus aggregate exports, see [Reproducible audio benchmark](benchmark.md).
To tune or bypass DSP stages and render a WAV without STT, see
[Configure a Satellite1 replay pipeline](modular.md).
For resumable grid and TPE searches with held-out validation, see
[Optimize a Satellite1 replay pipeline](optimization.md).
For paired comparisons and correlations between acoustic and STT changes, see
[Validate a Satellite1 replay pipeline](validation.md).

Start with an unmodified [six-channel raw capture](../../docs/raw-mic-capture.md).
The baseline models the `fixed_delay` ASR output (channel 0 to the ESP32):
mic East/West, stereo reference, zero added delay, 240-sample blocks, 10/5
AEC main/shadow phases, IC/VNR, NS and `AGC_PROFILE_ASR`. It runs the firmware
AEC frame processor and the pinned XMOS DSP libraries using host arithmetic.
It does not model USB scheduling, the ESP32, endpointing or wake-word detection.
The host stage order and settings live in `replay.c`; changes to firmware
orchestration in `audio_pipeline_t0.c` or `audio_pipeline_t1.c` must be
reflected there before comparing a modified build.

## Build once (Linux x86-64)

From the repository root, with CMake >= 3.21, GCC/G++ with C++20, Python 3.10
or 3.11 and its venv module installed:

```sh
git submodule update --init --recursive modules/core modules/voice
python3 -m venv build/audio-eval-venv
. build/audio-eval-venv/bin/activate
python -m pip install -r tools/audio_eval/requirements.txt
cmake -S tools/audio_eval -B build/audio-eval -DCMAKE_BUILD_TYPE=Release
cmake --build build/audio-eval -j4
```

Keep the venv active during the build for `xcore-opt` (XMOS VNR model conversion).

## Label, replay, compare

Copy `manifest.example.csv` next to your WAVs as `labels.csv`. Replace the
example intervals (seconds from the start, end exclusive), text and commands
with the actual ones. Include a little silence around utterances so DSP delay
doesn't cut off the last word. WAV paths are relative to the CSV. Use a distinct
command ID for every combination of action and values (e.g. `timer:5min` versus
`timer:15min`). Separate equivalent wordings with `|`. For playback alone leave
all three text fields empty.

```sh
python tools/audio_eval/evaluate.py recordings/labels.csv \
  --out build/eval-001 --candidate-stage ns \
  --wyoming tcp://localhost:10300 --language de
```

Replace the URI with the **STT** server used by Assist. Use `--model NAME` if
the server hosts multiple models. Alternatively `--stt-exec /path/to/adapter`
invokes an executable with one mono 16 kHz PCM16 WAV path. It must write the
UTF-8 transcript (empty for no speech) to stdout and exit nonzero on errors.
Without either STT option the tool renders all listening files and levels and
leaves recognition scores blank.

Each take is processed from sample zero with fresh adaptive state, then cut
at the same annotations. `raw` is mic East; `baseline` is the full chain.
`--candidate-stage ns` compares against the signal just before AGC;
`ic` gives the signal after interference cancellation, and `aec` gives mic
East immediately after echo cancellation. To compare a full pipeline, pass
`--candidate build/audio-eval/adec_replay`, `adec_alt_arch_replay` or
`referenceless_replay` (default stage `agc`). The ADEC runners compile the
firmware's delay-estimation and AEC frame code, including reference-dependent
IC bypass in the alternate architecture. `referenceless` is the IC/NS/AGC
design without AEC. The `bypass` and `empty` firmware variants correspond to
the raw East microphone on processed channel 0.

To compare a changed DSP build, keep the baseline binary and pass
`--candidate /path/to/new/replay`. The executable contract is `RUNNER STAGE OUTPUT.s32`,
with interleaved six-channel S32_LE on stdin and one S32_LE mono sample in
the output file per input sample. A four-mic candidate can use all six lanes.

* `summary.csv`: correct/total and number of nonempty transcripts by situation
  and variant; WER over all spoken
  reference words in that group. Lower WER is better. Equivalent numeric
  spellings can pass the command check yet differ in WER.
* `segments.csv`: expected command, transcript, matched command, correctness,
  level (RMS dBFS), and path to the exact clip sent to STT. `gained`/`lost`
  compares baseline to raw and candidate to baseline. The command score uses
  the annotated vocabulary after case, whitespace and punctuation normalization.
  A playback-only clip passes if no **labelled command** matched; inspect the
  transcript for other unwanted speech. If the manifest contains only playback
  and hence no command vocabulary, correctness is left blank. This is not
  Home Assistant intent execution.
* `take-*/`: full mono PCM32 outputs and PCM16 clips without gain normalization.
  Match playback loudness for listening comparisons; keep STT inputs unchanged.
* `run.json`: baseline/candidate paths and hashes, manifest hash and STT settings.
  Use a new output directory per run. A failed run can leave partial files.

For tuning, inspect newly lost commands first. For playback-only intervals,
compare raw vs `aec` RMS before judging the downstream gain stages. Reserve
separate takes for a final check, then confirm the winning setting on-device.

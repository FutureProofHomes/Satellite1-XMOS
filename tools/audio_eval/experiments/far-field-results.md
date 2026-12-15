# Satellite1 speech benchmark: nine existing German recordings

The original six-channel PCM32 WAVs were recorded with four microphones and two
speaker references at 16 kHz. Both references are all zero in every take. Take
`05` is the documented direct four-metre recording. Other takes include lateral
and indirect speech and two open-door/window conditions. This dataset cannot
establish Alexa equivalence, echo cancellation, a calibrated hardware frequency
response, or performance across speakers.

The primary recognition engine was Poseidon Wyoming
`TheTobyB/whisper-large-v3-turbo-german-ct2`, explicit language `de`. The
reference CSV has 145 words and includes literal pronunciations. Edits involving
numbers or unusual reference spellings can move WER without changing intent.

Files for reproduction: [instructions and metric definitions](../benchmark.md),
[variant parameters](far-field-variants.json) and
[speech and background windows plus the internal split](far-field-windows.json).
Original PCM start transients remain in these experiments. Aggregates use pooled
recognition errors and median signal metrics; per-take tail values are noted
where relevant.

## Baseline: nine takes / 145 words, native levels

| Output | WER | CER | SNR estimate | SRMR | Active speech |
|---|---:|---:|---:|---:|---:|
| Raw East | 17.24% | 10.18% | 20.76 dB | 2.61 | −60.20 dBFS |
| Raw West | 20.69% | 12.31% | 13.21 dB | 2.56 | −62.21 dBFS |
| Raw North | 22.07% | 15.74% | 21.02 dB | 2.65 | −60.08 dBFS |
| Raw South | 17.93% | 9.70% | 21.26 dB | 2.71 | −60.05 dBFS |
| Unaligned four-mic sum | 30.34% | 22.72% | 22.08 dB | 2.66 | −60.79 dBFS |
| After AEC | 14.48% | 8.05% | 20.75 dB | 2.61 | −60.27 dBFS |
| After IC | 15.17% | 8.99% | 18.20 dB | 2.50 | −62.43 dBFS |
| After NS | 18.62% | 10.89% | 23.85 dB | 3.32 | −63.07 dBFS |
| `fixed_delay` full | 11.03% | 7.22% | 20.68 dB | 3.20 | −9.74 dBFS |
| `fixed_delay` full, N/S | 17.93% | 13.25% | 22.49 dB | 3.43 | −10.06 dBFS |
| `referenceless` full | 9.66% | 5.56% | 20.84 dB | 3.14 | −9.65 dBFS |
| `develop` full | 17.24% | 12.19% | 7.79 dB | 3.17 | −9.16 dBFS |
| `develop` automatic pair selection | 18.62% | 12.54% | 7.79 dB | 3.21 | −9.16 dBFS |
| `develop` beamforming | 17.93% | 11.12% | 12.44 dB | 3.44 | −9.05 dBFS |

Baseline data are under `build/recordings/benchmark-baseline/`.
The Raw West SNR deficit persists across takes; despite it, switching the full
pipeline to N/S raises WER. NS improves the speech/pause power contrast after IC
by about 5.6 dB in the medians but does not reduce WER at its native low output
level. `develop` beamforming increases estimated SNR by about 4.7 dB over its
own baseline without improving WER. The higher pause levels in the `develop`
baseline are a bigger systematic difference than the active levels.

The original East peaks on `04` and `06` are about −13.6 and −10.8 dBFS
respectively, from the first sample. They are outliers for the raw stage, and
should not be interpreted as loud words. Baseline `fixed_delay` errors in this
run are concentrated in `02`, `06`, `08` (five each) plus one error in `01`.
There is no isolated reference interferer, known clean utterance, or RIR; as a
result SIR, SI-SDR, STOI/ESTOI, DRR, mel distance, and calibrated response are N/A.
SRMR and speech/pause SNR estimates are diagnostics rather than ranking targets.

## Iteration 1: native levels, tune split, five takes / 79 words

Checked the standard and referenceless chains, fixed output trims, fixed gain
after NS, IC and NS ablations, 80/150 Hz high-pass filters, individual microphone
gain, weighted pairs, and delay-and-sum with ±1.5 and ±3 sample steering
hypotheses. The full grid and per-take outputs are in
`build/recordings/benchmark-tune/`.

| Metric | Baseline `fixed_delay` | Current iteration: fixed NS gain +42 dB | Best variant on tune: AGC output −6 dB | Improvement vs baseline |
|---|---:|---:|---:|---:|
| WER | 7.59% (6/79) | 12.66% (10/79) | 5.06% (4/79) | −2.53 pp |
| CER | 3.39% | 6.57% | 2.33% | −1.06 pp |
| SNR estimate | 21.40 dB | 24.15 dB | 21.40 dB | 0.00 dB |
| Active level | −9.56 dBFS | −20.90 dBFS | −15.56 dBFS | −6.00 dB |
| Worst peak over five takes | −0.78 dBFS | −4.25 dBFS | −6.78 dBFS | +6.00 dB headroom |
| PCM32 rail samples | 0 | 0 | 0 | 0 |

The two-word improvement of −6 dB came entirely from `08` (turn to the entrance).
Direct four-metre take `05` was already error-free in both. The fixed-gain series
at +36/+42/+48 dB all had 10 errors; +48 dB clipped three samples. Skipping IC
or high-passing the NS output at 150 Hz raised estimated SNR to about 27–28 dB,
but still had 10 errors. The 150 Hz filter after AGC reached five errors, but
clipped 126 samples on one take. Neither fixed steering nor 80/20 E/W weighting
beat standard processing. These are isolated replay tests: no change in wake
reliability was measured.

## Iteration 2: repeat and refine output trim

| Metric | Baseline `fixed_delay` | Current iteration: repeat AGC output −6 dB | Best variant on repeat: `referenceless` | Improvement vs baseline |
|---|---:|---:|---:|---:|
| WER | 7.59% (6/79) | 8.86% (7/79) | 6.33% (5/79) | −1.27 pp |
| CER | 3.39% | 6.36% | 2.54% | −0.85 pp |
| SNR estimate | 21.40 dB | 21.40 dB | 21.45 dB | +0.05 dB |
| SRMR | 3.08 | 3.08 | 3.07 | −0.01 |
| Active level | −9.56 dBFS | −15.56 dBFS | −9.22 dBFS | +0.34 dB |

At −3 dB there were six errors; at −9 dB there were eight. The −6 dB variant
changed from four to seven errors with **identical PCM** across runs. For take
`05`, Whisper dropped “Sample Nummer fünf” on the repeat. This accounts for
the entire change and invalidates the apparent four-metre gain. There was no
repeatable benefit from new fixed gain or trim settings. `referenceless` was
chosen for the internal check because it scored five errors in both tune runs;
`trim-6` was carried as a control.

The separate matched-level run on the five tune takes (`--match-dbfs -26`)
gave five errors for the standard chain and nine for `referenceless`. The best
single mic, South, had 11; West had 21. The four-mic unaligned sum had 16.
This argues against switching channels based on SNR alone. The worse half-sample
steering hypothesis had 34 errors at its unnormalized gain in iteration 1;
after fixing zero-history interpolation and matching levels it still had 15
errors versus five for the standard chain. These steering probes are not
calibration of the lid or a known source direction.

Run files: `build/recordings/benchmark-trim-refine/` and
`build/recordings/benchmark-matched/`.

## Iteration 3: internal check, four takes / 66 words

| Metric | Baseline `fixed_delay` | Trim control −6 dB | Selected variant `referenceless` | Improvement vs baseline |
|---|---:|---:|---:|---:|
| WER | 15.15% (10/66) | 19.70% (13/66) | 13.64% (9/66) | −1.52 pp |
| CER | 11.80% | 14.48% | 9.38% | −2.42 pp |
| SNR estimate | 16.49 dB | 16.49 dB | 16.18 dB | −0.31 dB |
| SRMR | 3.58 | 3.58 | 3.57 | −0.01 |
| Active level | −10.30 dBFS | −16.30 dBFS | −10.34 dBFS | −0.04 dB |

The table uses the repeat (`build/recordings/benchmark-check-repeat/`).
On the first check (`build/recordings/benchmark-check/`), Whisper returned no
transcript for the baseline's `06`; the result was 22 errors overall, versus
10 on **identical PCM** in the repeat and the all-take run. `referenceless`
returned nine errors in all three runs. Its gain on `02` is partly offset by
losses on `06` and `09`. `referenceless` is the strongest current-branch
candidate for speech without device playback, but the measured gain is just
one word in the repeat check. The existing runner implements it without echo
cancellation; this comparison does not support using it during playback.

## Iteration 4: isolate the microphone pre-gain in `develop`

In the pinned `develop` replay only, bypass the fixed 10× (+20 dB) gain
immediately after PCM capture. Keep the two microphones, AEC, IC, NS and AGC
identical. This tests the gain independently of differences between the branch
snapshots. The rebuilt adapter's 10× mode produced the same STT PCM hashes as
the initial `develop` baseline on all nine takes.

| Metric | Baseline: 10× | Current iteration: 1× | Best variant: 1× | Improvement |
|---|---:|---:|---:|---:|
| WER, tune | 15.19% (12/79) | 7.59% (6/79) | 7.59% | −7.59 pp |
| WER, internal check | 19.70% (13/66) | 16.67% (11/66) | 16.67% | −3.03 pp |
| WER, both splits | 17.24% (25/145) | 11.72% (17/145) | 11.72% | −5.52 pp |
| CER, both splits | 12.19% | 7.10% | 7.10% | −5.09 pp |
| Pause RMS, both splits | −21.34 dBFS | −34.55 dBFS | −34.55 dBFS | −13.21 dB |
| Active level, both splits | −9.16 dBFS | −9.74 dBFS | −9.74 dBFS | −0.58 dB |
| SNR estimate, both splits | 7.79 dB | 20.68 dB | 20.68 dB | +12.89 dB |
| SRMR, both splits | 3.17 | 3.20 | 3.20 | +0.03 |
| Median peak, both splits | −0.24 dBFS | −1.14 dBFS | −1.14 dBFS | +0.90 dB headroom |
| PCM32 output rail samples | 0 | 0 | 0 | 0 |

The direct four-metre take (`05`) improved from one error to zero. This change
removes the pre-gain multiply and saturation on each mic channel, with no
added memory or lookahead. It is implemented as `develop-unity` for offline
use; the installed firmware was not changed. Benefit during device playback,
with very quiet speech, or in the wake-word path is unmeasured.
The 10× gain also saturates three PCM32 samples *before* DSP: sample zero on
East for `04`, and sample zero on both East and West for `06`. These events
are hidden by the later processing; none reaches the final PCM32 rail.
Run files: `build/recordings/benchmark-develop-gain-{tune,check}/`.

## Iteration 5: refine the pre-gain, five tune takes / 79 words

| Metric | Baseline: 10× | Current iteration: 2× / 4× | Best variant: 1× | Improvement vs baseline |
|---|---:|---:|---:|---:|
| WER | 15.19% (12/79) | 8.86% / 11.39% (7 / 9 errors) | 7.59% (6/79) | −7.59 pp |
| CER | 9.53% | 4.03% / 5.30% | 3.39% | −6.14 pp |
| SNR estimate | 7.79 dB | 18.84 / 14.57 dB | 21.40 dB | +13.61 dB |
| SRMR | 3.11 | 3.16 / 3.16 | 3.08 | −0.03 |
| Active level | −9.16 dBFS | −8.95 / −9.24 dBFS | −9.56 dBFS | −0.40 dB |

Neither intermediate gain beat unity, and the gain order matched the WER
order on the tune split. Keep unity as the `develop` candidate. The two
intermediate gains were not selected on, or scored against, the internal
check files. Run files: `build/recordings/benchmark-develop-gain-refine/`.

The repeat check (`build/recordings/benchmark-develop-gain-check-repeat/`)
produced the exact same PCM for both candidates on all four recordings.
Whisper changed one word on `06` at 1×. The repeat yielded 12/66 errors at
1× and 13/66 at 10×, compared with 11/66 and 13/66 in the first check. The
acoustic measurements and direction of the WER result reproduced; the
one-to-two-word advantage needs independent validation. The pooled primary
comparison and all 18 per-take rows are in
`build/recordings/benchmark-develop-final/`.

## Follow-up: four-microphone beamforming at unity gain

Replayed all nine original WAVs through the pinned `develop` two-microphone
and four-microphone beamforming pipelines with the same 1× input gain.
The two-mic native STT PCM hashes matched those from iteration 4 on all nine
takes. Both variants reached −26 dBFS active speech level in the matched run.

| Metric | Two microphones, 1× | Beamforming, 1× |
|---|---:|---:|
| WER, native | 11.72% (17/145) | 16.55% (24/145) |
| CER, native | 7.22% | 10.41% |
| WER, matched | 10.34% (15/145) | 17.24% (25/145) |
| CER, matched | 6.63% | 10.65% |
| Median SNR estimate | 20.68 dB | 25.10 dB |
| Median SRMR | 3.20 | 3.09 |
| Median active speech, native | −9.74 dBFS | −10.96 dBFS |
| Median peak, native | −1.14 dBFS | −1.37 dBFS |
| PCM32 output rail samples | 0 | 0 |

Beamforming had more word errors on seven takes and fewer on two, at both
levels. It helped on `02` (open balcony door) and `06` (speaking toward the
ceiling). Direct four-metre take `05` remained at zero errors with the two-mic
pipeline and three with beamforming even after level matching. Its estimated
SNR was actually lower with beamforming (23.04 vs 25.47 dB) despite the higher
median over all takes. The comparison is between complete pipelines: the
four-mic build also gives its interference canceller beam signals instead of
raw microphones. It does not isolate a defect in the steering filters.

Run files: `build/recordings/benchmark-unity-beam-native/` and
`build/recordings/benchmark-unity-beam-matched/`. Reproduce with
`--variants develop-unity develop-beamforming-unity`, and add
`--match-dbfs -26` for the matched run.

### Local Parakeet on the exact same STT inputs

Parakeet TDT 0.6B v3 INT8 via sherpa-onnx rescored the 36 existing PCM16 clips.
Each clip's PCM SHA-256 was verified against the Whisper run. The same
reference normalization and pooled error counting were used.

| Metric | Two microphones, 1× | Beamforming, 1× |
|---|---:|---:|
| WER, native | 42.76% (62/145) | 44.83% (65/145) |
| CER, native | 26.63% | 32.07% |
| WER, matched | 44.14% (64/145) | 44.83% (65/145) |
| CER, matched | 28.05% | 33.49% |

On the direct four-metre take `05`, the two-mic path made six errors versus
nine with beamforming at native level, and ten versus eleven at matched
level. Beamforming helped only on `08` in both Parakeet runs. Both engines
favoured two mics overall. Parakeet produced substantially more errors than
Whisper on these exact German inputs; the matched Parakeet WER difference
between pipelines was only one word. Outputs and model hashes are in
`build/recordings/benchmark-unity-beam-parakeet/`.

### Three-way 1× comparison with repeat Whisper decodes

The [frozen far-field panel](far-field-holdout.json) was exercised on the
same nine original takes before collecting any holdout. Two decodes per
distinct PCM input give 290 pooled reference words.

| Variant | Native WER | Level-matched WER | Median speech/pause SNR estimate |
|---|---:|---:|---:|
| East/West baseline | 11.38% (33/290) | 10.34% (30/290) | 20.68 dB |
| Four-mic automatic pair selection | 13.45% (39/290) | 11.72% (34/290) | 20.94 dB |
| Four-mic beamforming | 16.55% (48/290) | 17.24% (50/290) | 25.10 dB |

Automatic pair selection produced byte-identical native STT PCM on seven
of nine takes. On the direct four-metre take `05`, it and East/West both
gave zero word errors; beamforming gave six across the two decodes, with
and without level matching. Beamforming did improve the ceiling-directed
take `06`. This is a repeated comparison on the original recordings,
not independent far-field validation. Run files:
`build/recordings/far-field-panel-existing-{native,matched}/`.

### Speech level range

On the nine original takes, median active-speech level range was **15.3 dB**
for raw East, **15.1 dB** for the 1× two-mic pipeline and **17.9 dB** for the
1× beamforming pipeline. This describes level variation within speech,
separately from peak, noise floor and recognition scores. Per-take data are
in `build/recordings/benchmark-speech-range/`. Fixed-gain hardware dynamic
range remains unmeasured; the speech recordings are not stepped-tone tests.

## Stopping point and next measurement

The first [automated grid](quiet-room-search.json) ran all 24 configurations
on the five tune takes with two Whisper decodes per distinct input. The
current-branch 1× E/W host baseline remained best: **12/158 word errors
(7.59% WER)**. The top-ranked trial used the same stages and produced
bit-identical PCM. The best distinct candidate bypassed IC while keeping NS
and adaptive gain (**16/158, 10.13% WER**; 19.0 ms nominal DSP delay vs
58.5 ms). The best fixed-gain trial kept IC and NS at 40× output gain
(**18/158, 11.39% WER**). On the direct four-metre take, the baseline had
zero word errors in both decodes. None of the alternatives beat the baseline
on the tuning set; this run did not use the check split or a new session.
The [optimizer guide](../optimization.md) documents reproduction. Run files:
`build/recordings/optuna-quiet-grid/`.

For `develop`, the strongest actionable result is to remove fixed input
pre-gain and keep later processing and the E/W pair. For the current capture
branch, extra filters and gain changes did not produce a repeatable advantage;
`referenceless` is a comparison candidate for no-playback use. The original
`fixed_delay` remains the firmware reference.

The dataset offers little leverage for choosing more spatial filtering or
dereverberation: it has one speaker, one room, one explicitly documented direct
four-metre recording, no isolated interfering speech and no measured impulse
response. An adaptive beamformer could learn directions or interference from
new controlled takes; tuning adaptive weights on these same clips would not
establish that they generalize. A more complex dereverberation algorithm
would also need separate room/utterance data, adequate cycle/SRAM headroom and
a comparison to unity gain with identical inputs.

The next hardware check is a paired quiet-room test with the Echo at the same
position, identical commands from four metres, and wake failures counted.
Capture the actual Whisper input as well as the raw microphones. The sweep
with versus without the lid, at fixed frontal and lateral positions, remains
a separate calibration test for gain/phase differences between the four
microphone openings. Neither hardware measurement is represented in these WAVs.

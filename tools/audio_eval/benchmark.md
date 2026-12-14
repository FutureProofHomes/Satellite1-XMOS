# Reproducible Satellite1 audio benchmark

The benchmark runs the six-channel captures through the same variants with
fresh DSP state for each take. The current-branch reference is `baseline`
(`fixed_delay`, East/West, AEC → IC/VNR → NS → ASR AGC). `develop-baseline`
is a separate reference: the pinned `develop` snapshot has a 10× input gain
and newer DSP libraries. Compare variants within each reference first.

See the [nine-take experiment report](experiments/far-field-results.md) for
results, iteration decisions and outliers.

## Build and run

Follow the [host replay build](README.md#build-once-linux-x86-64), then install:

```sh
python -m pip install -r tools/audio_eval/requirements_benchmark.txt
# Optional reference-free SRMR. Keep the NumPy constraint of xmos-ai-tools:
python -m pip install 'numpy<2' 'matplotlib<3.11' \
  'srmrpy @ git+https://github.com/jfsantos/SRMRpy.git@fee009779cef96bed34db3a7e31d10f3ad1ea133'
```

For the optional `develop-*` variants, use revision
`57d883101e8e85a0c52775d907c4de2f71a01195` with its pinned submodules. Build
against that checkout (do not mix its libraries into the current-branch
runner):

```sh
cmake -S tools/audio_eval/array_host -B build/audio-eval-array \
  -DSATELLITE_SOURCE=/absolute/path/to/develop-checkout -DCMAKE_BUILD_TYPE=Release
cmake --build build/audio-eval-array -j4
```

Run from the root of the repository:

```sh
python tools/audio_eval/benchmark.py build/recordings/sat1-samples/eval-labels.csv \
  --config tools/audio_eval/experiments/far-field-variants.json \
  --measurements tools/audio_eval/experiments/far-field-windows.json \
  --variants raw-east raw-west raw-north raw-south sum-ew sum-ns sum-four \
    aec ic ns baseline full-ns-pair referenceless adec adec-alt \
    develop-baseline develop-pair-selection develop-beamforming \
  --baseline baseline --srmr --jobs 3 \
  --wyoming tcp://poseidon:10300 --model TheTobyB/whisper-large-v3-turbo-german-ct2 \
  --out build/recordings/benchmark-baseline
```

Omit unavailable `develop-*` variants or `--srmr` as needed. For a different
dataset use the [same label CSV format](README.md#label-replay-compare) and
write measurement windows against paths relative to that CSV. For local
recognizers use `--stt-exec`; without a backend, recognition scores are N/A.
To render the quiet-room candidate, select `--variants baseline referenceless`
instead of the complete list. The `develop-unity` experiment uses the same
firmware DSP stages as `develop-baseline`, bypassing only the 10× microphone
gain inside the array host adapter.
Process variants at native level for deployment comparisons. As a secondary
diagnostic, `--match-dbfs -26` requests the same STT active level per signal,
reducing the boost if necessary to leave 1% peak headroom. It uses the full
segment, is not a real-time gain algorithm and does not change the reported
native signal metrics. `stt_active_dbfs` records the achieved level.

For a grid, pass its list of variant names and `--split tune`; only evaluate
the selected variant(s), controls and baseline with `--split check` in a new
output directory. Choose by pooled WER then pooled CER. Pool edit counts over
all reference words/characters rather than averaging rates by take. Spaces
count in CER after normalization. The supplied split is an internal check:
these nine takes have the same room and speaker and were used previously.
No independent device, session or speaker is held out.

### Results and traceability

- `segments.csv`: per-recording/segment results and transcripts, PCM SHA-256,
  exact STT input gain and the path of the PCM16 WAV sent to recognition.
- `summary.csv` and `summary.md`: aggregate results plus a baseline/current/best
  table (last listed variant is current; best is lowest WER, then CER).
- `distribution.json`: number of valid observations, median, 10th and 90th
  percentiles for each diagnostic. Unknown entries are null (empty in CSV).
- `run.json`: resolved DSP configuration, per-take annotation and input hash,
  binary and source hashes, dependency versions, recognition settings and
  hashes for additional references. Use a fresh output directory for each run.

Audio, transcripts and the full result files stay in the local build tree.
The benchmark reports the effects of processing on these reference transcripts,
not Wake Word/Assist command success or an Alexa comparison.

## What the metrics measure

| Metric | Existing recordings | Method / additional recording requirements |
|---|---|---|
| WER / CER | Available | Whisper via Wyoming on Poseidon; jiwer; existing hand-corrected text and consistent normalization. |
| Token negative log-likelihood | N/A | Wyoming returns the transcription, without scores against the ground-truth tokens. |
| SNR | Estimated only | Subtract mean background power from mean power in the annotated speech window and divide by background power. Assumes approximately stationary, uncorrelated background. After adaptive processing, pause noise may differ from noise under speech. |
| SIR | N/A | Requires isolated target and interferer contributions at the evaluated output. |
| SI-SDR, STOI, ESTOI | N/A | Require the same utterance recorded clean, with known alignment; use zero-mean SI-SDR and `pystoi` when supplied. |
| SRMR | Reference-free estimate | SRMRpy fast gammatone modulation-energy ratio; responds to speech content and filtering as well as reverberation. |
| DRR | N/A | Requires a measured impulse response with an identified direct arrival window. |
| Mel-spectral distance | N/A | RMS-matched, frame-aligned log-mel RMSE, 40 bands, 25 ms windows, 10 ms advance, 60 dB floor relative to reference maximum. Requires a clean aligned reference. |
| Active speech level | Available | 90th percentile RMS of complete 100 ms blocks in the labelled speech window; a reproducible proxy for active level, not ITU P.56. |
| Active-speech level range | Available | `speech_level_range_db`: P95 minus P10 of 100 ms block RMS in dBFS. Blocks are taken separately within each labelled speech window, without bridging gaps. To screen out pauses, keep blocks within 25 dB of the P90 level and at least 6 dB above the measured background when one is available. Fewer than ten eligible blocks gives N/A. A larger range is not inherently better for STT. |
| Peak / clipping | Available | Absolute peak and fraction of samples at either PCM32 rail. A low rate does not exclude analog distortion or earlier clipping masked by a later stage. |
| Hardware dynamic range | N/A for the speech captures | Output noise floor to the highest passing calibrated tone step at fixed gain. See the separate procedure below. |
| Frequency response | N/A for a calibrated response | Report Welch speech band power relative to total 80–7600 Hz as a **spectral diagnostic**. Speech alone cannot measure the acoustic transfer function. |

Annotate quiet windows away from file-start spikes or speech tails. The supplied
windows are from manual inspection of the original takes. The main measurement
keeps the original startup samples in the peak, clipping and STT measurements.
`discard_start_s` can zero the first microphone samples in a separately named
experiment, before all variants, with no change to the original WAVs.

For new recordings, `references` in a take's annotation is keyed by variant.
`clean` takes a mono 16 kHz WAV and requires `delay_samples` (positive if output
is later); the tool trims to the overlapping part. The clean-waveform and
separated component measurements require whole-take labels. Optional
`speech_component`, `noise_component`, and `interference_component` take
same-length mono 16 kHz WAVs of contributions **at that variant's output**;
do not estimate them by processing isolated inputs through differently adapted
nonlinear stages. For DRR, supply mono `rir` plus `[start, end)` `direct_samples`
at 16 kHz. For a calibrated response, supply calibrated
`frequency_response` rows `[Hz, measured_dB, target_dB]`; the tool reports RMS
error over 250–4000 Hz. Paths are relative to the measurements JSON.

## Measure fixed-gain hardware dynamic range

1. Select the input channel and keep its gain, microphone, geometry and
   capture settings fixed. Use raw PCM or a fixed-gain path; disable AGC, NS
   and other adaptive processing. Record a quiet PCM WAV of at least one
   second. The measured floor includes any acoustic background present.
2. Record a stepped sine (by default 1 kHz) from a source clean at the
   requested SPLs. Keep source and device positions fixed, calibrate SPL
   at the device position, and increase the level until at least one step
   above the clean steps clips or fails the distortion threshold. Label at
   least 250 ms of the settled portion of each step, excluding transitions:

   ```csv
   start_s,end_s,input_db_spl
   0.25,0.75,70
   1.25,1.75,80
   2.25,2.75,90
   ```

3. Use the same channel and PCM format (16, 24 or 32 bit at 16 kHz) in both
   WAVs. Run one measurement per hardware channel and gain setting:

   ```sh
   python tools/audio_eval/hardware_range.py \
     --noise quiet.wav --tones stepped.wav --steps levels.csv \
     --channel 1 --gain-label 'Satellite1 East, 1×, raw microphone' \
     --out build/hardware-range-east
   ```

The tool fits the tone fundamental near the expected frequency and measures
THD+N as residual RMS relative to the fundamental. A step must avoid digital
clipping and stay at or below −40 dB THD+N (1% by default, configurable).
`steps.csv` records the readings and decisions. `summary.json` reports the
quiet RMS, highest passing tone RMS and their difference in dB. It labels the
result **lower_bound** if the highest tested level still passes, or
**no_passing_step** with a null range if no step passes.
`run.json` fingerprints the captures, step labels and tool settings. This
measurement is specific to the source, frequency, ambient noise, and fixed
gain used. The lid sweep for phase/frequency response is a separate test.

## Deployment constraints

The host `ns-only` tap bypasses IC while continuing to use XMOS NS and the
AEC output. Host gain, mix and filter variants are **offline implementations**
of causal operations, evaluated with fixed parameters and PCM saturation:

| Operation | Incremental work and state (estimate) | Added latency |
|---|---|---|
| Fixed gain or trim | One multiply and saturation per sample, one coefficient, no history; wide intermediate for positive gain | No additional samples |
| Weighted microphone mix | Up to four multiplies per sample and an accumulator; normalize absolute weights to avoid sum overflow | No buffering for zero delays |
| Fractional delay probes | Up to two taps per delayed microphone, a few samples of ring history; linear interpolation is not phase-flat at high frequencies | Up to 3 samples (0.188 ms) |
| 80/150 Hz high-pass | One biquad, roughly five multiplies per sample, five coefficients and two states (28 bytes at 32 bits); quantize and verify poles/headroom before deployment | No block lookahead; frequency-dependent group delay |
| Existing four-mic array | Eight beams share 16 11-tap fractional-delay paths (about 2.8 million tap MAC/s at 16 kHz before vectorization), plus crossfade and selection. Fractional filters and mic history account for about 380 bytes, excluding metadata, frame scratch and the different AEC topology. | Beamformer bulk delay is 5 samples (0.313 ms), excluding the rest of the DSP |
| NS after AEC, bypassing IC | Removes IC filtering/VNR adaptation; NS still runs. This variant replaces AGC with fixed gain. | Avoids the library's IC delay of 632 samples (39.5 ms) in the current-branch library |

These are operation/state estimates, not XU316 cycle or SRAM measurements.
The replay omits RTOS, streaming transport and on-device wake-word/endpoint
behaviour. More complex spatial or dereverberation stages need independent
noisy/reverberant takes and hardware timing evidence before deployment.

# Configure a Satellite1 replay pipeline

Build the [host replays](README.md#build-once-linux-x86-64) once and install
`tools/audio_eval/requirements_benchmark.txt`. Then edit the
[example JSON](experiments/modular-example.json) and render directly:

```sh
python tools/audio_eval/modular.py path/to/capture.wav \
  --config tools/audio_eval/experiments/modular-example.json \
  --out build/modular-output.wav
```

The input is a six-channel 16 kHz PCM32 capture; the output is a mono PCM32 WAV.
The renderer runs no recognizer and does no benchmarking. DSP state starts
fresh for every capture. The pipeline order is **input routing → AEC → IC/VNR
→ NS → AGC → output filter**. An empty object `{}` is the original
capture-branch `fixed_delay` chain. The default does not apply the separate
`develop` branch's 10× gain; set `input.gain_db` to `20` to add it.

Set any DSP stage to `false` or set its `enabled` field to `false`. The
disabled stage preserves audio at its input and does not add its delay.
You can keep its tuned parameters in the object while it is disabled.
Unknown parameters and out-of-range values on **enabled** stages are
errors. Omit a parameter to use the XMOS library or runner default.
`true` is shorthand for an enabled stage with defaults.

```json
{
  "aec": {"mode": "fixed_delay", "main_phases": 8, "shadow_phases": 4},
  "ic": {"enabled": false, "input_vnr_threshold": 0.5},
  "ns": {"alpha_d": 0.95, "reset_period": 2400},
  "agc": {"mode": "fixed", "gain": 4},
  "filter": {"type": "highpass", "cutoff_hz": 80, "order": 2}
}
```

For an intermediate output, disable all the stages after the one you want
to inspect. To route an unprocessed mic to the output, disable every DSP
stage and select the mic for lane 0. The output retains the capture's
duration, including the initial latency of the stages that are enabled.

## Input and output

- `input.microphones` and `input.references` each contain **two output
  lanes**, with a list of `[source_channel, weight, delay_samples]` taps per
  lane. Channel numbers are zero-based: East, West, North, South are 0–3;
  speaker references are 4 and 5. The first mic lane is the target and
  the second is the IC reference. The default uses East/West and the two
  unmixed speaker references. An empty lane mutes it. Per-lane absolute
  weights may sum to at most one. Delays are nonnegative, with linear
  fractional-sample interpolation and zero initial history.
- `input.gain_db` applies to the two microphone lanes after routing and
  before DSP, with PCM32 saturation. It does not change the speaker references.
- `input.beamforming` can replace explicit mic routing with two **fixed
  delay-and-sum** beams. Set `azimuth_deg`, `reference_azimuth_deg` (defaults
  to opposite), `radius_mm` (32.08), and `sound_speed_m_s` (343). In the
  channel coordinate system, East is 0° and North is 90°. This is a causal
  offline implementation with linear interpolation. The `develop` firmware's
  adaptive beam selection and its fractional FIR implementation are still
  available as whole-pipeline replays, with their own firmware settings.
- `filter` is disabled by default. When enabled it is a causal Butterworth
  `highpass` or `lowpass`, with `cutoff_hz` and integer `order` (1–8).
  Its enabled defaults are an 80 Hz, second-order high-pass.

## Runtime parameters

Use the names below as fields **inside** the indicated stage object. Gains
and coefficients are linear unless the name specifies another unit. The
parameter names correspond to the [XMOS API configuration fields](../../modules/voice/modules),
with shorter names for some fixed-point or adaptation fields.

| Stage | Parameters |
|---|---|
| AEC algorithm | `mode`: `fixed_delay` (default), `adec`, or `adec_alt_arch`. For `adec` modes use `adec_bypass` to bypass automatic delay monitoring and `adec_trigger` to force one startup estimation cycle. The alternative architecture also supports `ic_bypass_on_reference` to control automatic IC bypass when speaker playback is detected. |
| Fixed AEC topology | `main_phases` (1–10), `shadow_phases` (1–5, at most `main_phases`). Each phase is 240 samples. Use the speaker or mic tap delays to compensate a known offset. |
| Fixed AEC adaptation | `adaptation` (0 auto, 1 forced on, 2 forced off), `force_mu`, `coh_alpha`, `coh_slow_alpha`, `coh_thresh_slow`, `coh_thresh_abs`, `mu_scalar`, `eps`, `thresh_minus20db`, `x_energy_thresh`, `mu_coh_time`, `mu_shad_time`. |
| Fixed AEC shadow and normalization | `shadow_mu`, `shadow_sigma_thresh`, `shadow_copy_thresh`, `shadow_reset_thresh`, `shadow_delay_thresh`, `shadow_x_energy_thresh`, `shadow_better_thresh`, `shadow_zero_thresh`, `shadow_reset_timer`, `gamma_log2`, `sigma_xx_shift`, `delta_force_on`, `delta_min`, `ema_alpha`. These and the preceding two groups are specific to `fixed_delay`. |
| IC filter and adaptation | `adapt` enables updates, `adaptation` selects auto/forced-on/forced-off as above, and `filter_bypass` passes the delayed target without cancellation. Tune `gamma_log2`, `sigma_xx_shift`, `ema_alpha`, `delta`, `energy_alpha`, `fast_ratio_threshold`, `hold_leakage`, `recovery_leakage`, `input_vnr_threshold`, `input_vnr_threshold_low`, `input_vnr_threshold_high`, and `adapt_counter_limit`. Set `enabled: false` to remove IC entirely, including its delay. |
| IC voice estimation (VNR) | `vnr` enables voice estimation, `vnr_alpha` smooths the estimate, and `vnr_threshold` is the output threshold reported to AGC. With VNR off, IC adaptation receives zero voice probability; disable `adapt` too if the filter should not update. |
| NS | `delta`, `alpha_d`, `alpha_s`, `alpha_p`, `reset_period` (samples; at least one 240-sample frame). The library's complementary coefficients are kept in sync automatically. |
| AGC profile and level | `mode`: `asr` (default) or `fixed` (defaults to unity gain). `gain`, `min_gain`, `max_gain`, `lower_threshold`, `upper_threshold`, `gain_inc`, `gain_dec`, `adapt`, `adapt_on_vnr`, `soft_clipping`. By default AGC stops using VNR when IC or VNR is disabled; explicitly enabling `adapt_on_vnr` without VNR is an error. |
| AGC loss control | `lc_enabled`, `lc_n_frame_far`, `lc_n_frame_near`, `lc_corr_threshold`, `lc_bg_power_gamma`, `lc_gamma_inc`, `lc_gamma_dec`, `lc_far_delta`, `lc_near_delta`, `lc_near_delta_far_active`, `lc_gain_max`, `lc_gain_double_talk`, `lc_gain_silence`, `lc_gain_min`. Requires AEC. The ASR and fixed profiles leave loss control off; supply the loss-control coefficients when enabling it. |

This configures the **host** replay, not the flashed firmware. The VNR
model, IC filter dimensions, DSP frame shape, and ADEC filter topology
remain library or firmware build choices. To reuse a modular preset in the
benchmark later, put the same object under
`"variants": {"my-variant": {"pipeline": { ... }}}`. The old runner
arguments, manifest and variant formats still work.

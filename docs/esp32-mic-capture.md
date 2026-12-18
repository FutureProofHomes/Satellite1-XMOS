# Raw mic capture through the Satellite1 ESP32 port

The factory-assembled Satellite1.1 Smart Speaker exposes the ESP32's USB-C
port. This development firmware pair sends capture audio over the board's
internal I²S link, then out the ESP32's USB serial port. No enclosure
disassembly or network access is required for USB recording. The Wi-Fi
variant also streams captures over TCP, so the Satellite1 can be powered
from a wall adapter while you record from another machine.

The recorder writes a six-channel, signed 32-bit PCM WAV at 16 kHz. Channels
1–4 are the unprocessed PCM from the East, West, North, and South microphones.
Channels 5–6 are the left and right digital speaker feed, decimated to 16 kHz
and stored with 24 significant bits. The ESP32 bridge reserves the low eight
bits of each reference word for alignment and continuity checks; mic words
retain all 32 bits. No mic gain, AEC, IC, NS, or AGC is applied.

## Build and install

1. Build the XMOS factory image with XTC 15.3.0 and the pinned repository
   submodules, using the [normal XMOS build setup](raw-mic-capture.md#build-and-flash):

   ```sh
   cmake -B build/raw-capture-podman --toolchain xmos_cmake_toolchain/xs3a.cmake
   cmake --build build/raw-capture-podman \
     --target create_flash_img_satellite1_firmware_raw_capture_esp
   ```

2. With Python 3.12 or newer, install `esphome==2026.10.2` in a
   virtual environment. From the repository root, build the ESP32 firmware:

   ```sh
   ESPHOME_BUILD_PATH="$PWD/build/esp-capture-bridge" \
     esphome compile tools/esp_capture/bridge.yaml
   ```

   The bridge embeds the XMOS factory image and its MD5. If you use another
   build directory or version, override `xmos_image`, `xmos_md5` (both absolute
   paths), and `xmos_version` with ESPHome's `-s NAME VALUE` options.

3. Keep your original ESPHome configuration or firmware backup so you can
   restore both processors. The bridge temporarily replaces the ESP32 speaker
   firmware; Assist and Home Assistant controls are unavailable in this mode.
   Install the bridge over the exposed USB port, then explicitly program the
   embedded XMOS firmware:

   ```sh
   ESPHOME_BUILD_PATH="$PWD/build/esp-capture-bridge" \
     esphome upload tools/esp_capture/bridge.yaml --device /dev/ttyACM0
   python tools/esp_capture/record.py --port /dev/ttyACM0 flash-xmos
   ```

   Close any serial monitor first. The `flash-xmos` command waits for the
   vendor flasher to report a verified image.

## Enable Wi-Fi recording

Use `tools/esp_capture/bridge-wifi.yaml` instead of `bridge.yaml` in the
ESPHome **compile** and **USB upload** commands above. Both variants use the
same XMOS capture image. Run `record.py --port /dev/ttyACM0 flash-xmos` over
USB if that image isn't already installed. USB remains available for capture
and recovery, including when Wi-Fi cannot connect.

Create `tools/esp_capture/secrets.yaml` (ignored by Git):

```yaml
wifi_ssid: "your network"
wifi_password: "your Wi-Fi password"
sat1_capture_token: "paste the 64 lowercase hex characters here"
```

Generate the token with `python -c 'import secrets; print(secrets.token_hex(32))'`.
Set `SAT1_CAPTURE_TOKEN` on the recorder machine to the same value; for
example, in Bash enter `read -rs SAT1_CAPTURE_TOKEN; export SAT1_CAPTURE_TOKEN`
and paste the token. Use the capture bridge only on a trusted LAN: the token,
audio, and playback traffic are not encrypted. This capture config has no OTA
listener or Home Assistant API.

After connecting to Wi-Fi, record with:

```sh
python tools/esp_capture/record.py --host satellite1-raw-capture.local \
  record capture.wav --seconds 30
```

Use the device's IPv4 address if `.local` discovery isn't available. The
bridge listens on TCP port `6054`. Add `--playback playback.wav` (and
optionally `--digital-playback`) just as for USB. Only one capture can run at
a time, and the recorder publishes the WAV only after validating the sample
sequence and receiving confirmation that the take ended.

## Record over USB

Run the recorder from Linux, using the Satellite1's USB serial device.

For four mics with silent speaker references:

```sh
python tools/esp_capture/record.py --port /dev/ttyACM0 record capture.wav --seconds 30
```

For playback through the Satellite1 speaker while recording, prepare a stereo
16 kHz PCM16 WAV and allow two seconds of silence on either side:

```sh
ffmpeg -i music.mp3 -t 15 -vn -af volume=-12dB -ac 2 -ar 16000 \
  -c:a pcm_s16le playback.wav
python tools/esp_capture/record.py --port /dev/ttyACM0 \
  record capture.wav --seconds 30 --playback playback.wav
```

Verify that you can hear the clip from the speaker. The amplifier needs
adequate USB-C power; a PC port may provide enough power for recording but
not for speaker playback. When testing echo cancellation, use a connection
that supports both USB data and sufficient power at the Satellite1. The
speaker references are digital feeds and can contain signal even if the
amplifier could not play it.

For a digital loopback test without enabling the amp, add
`--digital-playback` to the playback command.

The recorder rejects a capture if it detects a missing sample or loses I²S
alignment. See [the channel map and analysis instructions](raw-mic-capture.md)
for inspecting the WAV. Restore your normal ESPHome firmware and its matching
XMOS image when finished.

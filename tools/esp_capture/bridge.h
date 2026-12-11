#pragma once

#include <atomic>
#include <cstdint>
#include <cstring>

#include "driver/i2s_std.h"
#include "driver/usb_serial_jtag.h"
#include "esphome/components/tas2780/tas2780.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

namespace sat1_capture {

// Each USB transfer covers 15 ms: 720 stereo I2S frames or 240 stereo
// playback frames. The XMOS is the I2S clock source.
constexpr size_t I2S_FRAMES = 720;
constexpr size_t PLAYBACK_FRAMES = I2S_FRAMES / 3;
constexpr size_t DMA_DESCRIPTORS = 24;
constexpr size_t DMA_FRAMES = 240;
constexpr uint32_t IO_TIMEOUT_MS = 250;
constexpr char RECORD_COMMAND[] = "SAT1REC1";
constexpr char PLAY_COMMAND[] = "SAT1PLY1";
constexpr char DIGITAL_PLAY_COMMAND[] = "SAT1DIG1";
constexpr char FLASH_COMMAND[] = "SAT1FLS1";
constexpr char CAPTURE_READY[] = "SAT1PCM1";
constexpr char CAPTURE_NO_SPEAKER[] = "SAT1PCM0";
constexpr char CAPTURE_END[] = "SAT1END1";
constexpr char FLASH_OK[] = "SAT1OK01";
constexpr char FLASH_FAILED[] = "SAT1ERR1";

enum class FlashState { IDLE, REQUESTED, BUSY, SUCCEEDED, FAILED };
static std::atomic<FlashState> flash_state{FlashState::IDLE};
static std::atomic<bool> playback_active{false};
enum class SpeakerState { STARTING, READY, FAILED };
static std::atomic<SpeakerState> speaker_state{SpeakerState::STARTING};
static std::atomic<bool> rx_overflow{false};
static i2s_chan_handle_t rx_channel;
static i2s_chan_handle_t tx_channel;
static int32_t i2s_block[I2S_FRAMES][2];
static int16_t playback_block[PLAYBACK_FRAMES][2];

inline bool playing() { return playback_active.load(); }

inline bool take_flash_request() {
  auto requested = FlashState::REQUESTED;
  return flash_state.compare_exchange_strong(requested, FlashState::BUSY);
}

inline void flash_finished(bool success) {
  auto busy = FlashState::BUSY;
  flash_state.compare_exchange_strong(busy, success ? FlashState::SUCCEEDED : FlashState::FAILED);
}

inline void update_speaker(esphome::tas2780::TAS2780 &dac) {
  static bool requested;
  const bool play = playing();
  if (play != requested) {
    requested = play;
    if (play) {
      dac.set_mute_on();
      dac.set_volume(0.20f);
      dac.activate();
    } else {
      dac.set_mute_on();
      dac.deactivate();
    }
  }
  if (play && speaker_state.load() == SpeakerState::STARTING) {
    if (dac.is_active()) {
      speaker_state.store(dac.set_mute_off() ? SpeakerState::READY : SpeakerState::FAILED);
    } else if (dac.activation_failed()) {
      speaker_state.store(SpeakerState::FAILED);
    }
  }
}

static bool IRAM_ATTR on_rx_overflow(i2s_chan_handle_t, i2s_event_data_t *, void *flag) {
  static_cast<std::atomic<bool> *>(flag)->store(true, std::memory_order_relaxed);
  return false;
}

inline bool read_usb(void *buffer, size_t count) {
  auto *data = static_cast<uint8_t *>(buffer);
  size_t offset = 0;
  while (offset < count) {
    int received = usb_serial_jtag_read_bytes(data + offset, count - offset, pdMS_TO_TICKS(IO_TIMEOUT_MS));
    if (received <= 0) {
      return false;
    }
    offset += received;
  }
  return true;
}

inline bool write_usb(const void *buffer, size_t count) {
  return usb_serial_jtag_write_bytes(buffer, count, pdMS_TO_TICKS(IO_TIMEOUT_MS)) == static_cast<int>(count);
}

inline void report_capture_error(const char *error) {
  // The host is waiting for a full capture block. Keep that length even
  // when no more audio is available.
  constexpr char prefix[] = "SAT1ERR!";
  memset(i2s_block, 0, sizeof(i2s_block));
  auto *message = reinterpret_cast<char *>(i2s_block);
  memcpy(message, prefix, sizeof(prefix) - 1);
  strncpy(message + sizeof(prefix) - 1, error, sizeof(i2s_block) - sizeof(prefix));
  write_usb(i2s_block, sizeof(i2s_block));
}

inline void capture(bool play, bool drive_speaker) {
  // The driver retains TX DMA memory between runs. Clear the full ring before
  // starting, including after an aborted take with queued speaker samples.
  memset(i2s_block, 0, sizeof(i2s_block));
  static_assert(DMA_DESCRIPTORS * DMA_FRAMES % I2S_FRAMES == 0);
  for (size_t frames = 0; frames < DMA_DESCRIPTORS * DMA_FRAMES; frames += I2S_FRAMES) {
    size_t loaded;
    if (i2s_channel_preload_data(tx_channel, i2s_block, sizeof(i2s_block), &loaded) != ESP_OK ||
        loaded != sizeof(i2s_block)) {
      return;
    }
  }

  if (i2s_channel_enable(tx_channel) != ESP_OK) {
    return;
  }
  speaker_state.store(SpeakerState::STARTING);
  playback_active.store(drive_speaker);
  // Power-up and I2C traffic can stall the board while the amplifier
  // settles. Finish that before starting the capture DMA.
  const TickType_t started = xTaskGetTickCount();
  while (drive_speaker && speaker_state.load() == SpeakerState::STARTING &&
         xTaskGetTickCount() - started < pdMS_TO_TICKS(1000)) {
    vTaskDelay(pdMS_TO_TICKS(10));
  }
  rx_overflow.store(false, std::memory_order_relaxed);
  if (i2s_channel_enable(rx_channel) != ESP_OK) {
    playback_active.store(false);
    i2s_channel_disable(tx_channel);
    return;
  }

  const auto *ready = !drive_speaker || speaker_state.load() == SpeakerState::READY
                          ? CAPTURE_READY : CAPTURE_NO_SPEAKER;
  bool finished = false;
  if (write_usb(ready, sizeof(CAPTURE_READY) - 1)) {
    for (;;) {
      if (rx_overflow.load(std::memory_order_relaxed)) {
        report_capture_error("I2S capture DMA overflow");
        break;
      }
      size_t transferred;
      if (i2s_channel_read(rx_channel, i2s_block, sizeof(i2s_block), &transferred, IO_TIMEOUT_MS) != ESP_OK ||
          transferred != sizeof(i2s_block)) {
        report_capture_error("I2S capture read timed out");
        break;
      }
      if (!write_usb(i2s_block, sizeof(i2s_block))) {
        break;
      }

      char command;
      if (!read_usb(&command, 1)) {
        break;
      }
      if (command == 'Q') {
        finished = !rx_overflow.load(std::memory_order_relaxed);
        break;
      }
      if (command != 'P' || !read_usb(playback_block, sizeof(playback_block))) {
        break;
      }
      for (size_t frame = 0; frame < PLAYBACK_FRAMES; ++frame) {
        // The PC sends 16 kHz PCM. Hold each stereo sample for three I2S frames.
        const int32_t left = play ? int32_t(playback_block[frame][0]) * 65536 : 0;
        const int32_t right = play ? int32_t(playback_block[frame][1]) * 65536 : 0;
        for (size_t slot = 0; slot < 3; ++slot) {
          i2s_block[3 * frame + slot][0] = left;
          i2s_block[3 * frame + slot][1] = right;
        }
      }
      if (i2s_channel_write(tx_channel, i2s_block, sizeof(i2s_block), &transferred, IO_TIMEOUT_MS) != ESP_OK ||
          transferred != sizeof(i2s_block)) {
        report_capture_error("I2S playback write timed out");
        break;
      }
    }
  }
  playback_active.store(false);
  i2s_channel_disable(tx_channel);
  i2s_channel_disable(rx_channel);
  if (finished) {
    write_usb(CAPTURE_END, sizeof(CAPTURE_END) - 1);
  }
}

inline void bridge_task(void *) {
  char command[sizeof(RECORD_COMMAND) - 1] = {};
  for (;;) {
    char next;
    if (!read_usb(&next, 1)) {
      memset(command, 0, sizeof(command));
      continue;
    }
    memmove(command, command + 1, sizeof(command) - 1);
    command[sizeof(command) - 1] = next;
    if (memcmp(command, FLASH_COMMAND, sizeof(command)) == 0) {
      flash_state.store(FlashState::REQUESTED);
      FlashState result;
      do {
        vTaskDelay(pdMS_TO_TICKS(20));
        result = flash_state.load();
      } while (result == FlashState::REQUESTED || result == FlashState::BUSY);
      const char *reply = result == FlashState::SUCCEEDED ? FLASH_OK : FLASH_FAILED;
      write_usb(reply, sizeof(FLASH_OK) - 1);
      flash_state.store(FlashState::IDLE);
    } else if (memcmp(command, RECORD_COMMAND, sizeof(command)) == 0) {
      capture(false, false);
    } else if (memcmp(command, PLAY_COMMAND, sizeof(command)) == 0) {
      capture(true, true);
    } else if (memcmp(command, DIGITAL_PLAY_COMMAND, sizeof(command)) == 0) {
      capture(true, false);
    }
  }
}

inline void start() {
  usb_serial_jtag_driver_config_t usb = {.tx_buffer_size = 16384, .rx_buffer_size = 4096};
  ESP_ERROR_CHECK(usb_serial_jtag_driver_install(&usb));
  i2s_chan_config_t channels = I2S_CHANNEL_DEFAULT_CONFIG(I2S_NUM_0, I2S_ROLE_SLAVE);
  channels.dma_desc_num = DMA_DESCRIPTORS;
  channels.dma_frame_num = DMA_FRAMES;
  channels.auto_clear = true;
  ESP_ERROR_CHECK(i2s_new_channel(&channels, &tx_channel, &rx_channel));
  const i2s_std_config_t i2s = {
      .clk_cfg = I2S_STD_CLK_DEFAULT_CONFIG(48000),
      .slot_cfg = I2S_STD_PHILIPS_SLOT_DEFAULT_CONFIG(I2S_DATA_BIT_WIDTH_32BIT, I2S_SLOT_MODE_STEREO),
      .gpio_cfg = {.mclk = I2S_GPIO_UNUSED, .bclk = GPIO_NUM_8, .ws = GPIO_NUM_7,
                   .dout = GPIO_NUM_9, .din = GPIO_NUM_15, .invert_flags = {}}};
  ESP_ERROR_CHECK(i2s_channel_init_std_mode(tx_channel, &i2s));
  ESP_ERROR_CHECK(i2s_channel_init_std_mode(rx_channel, &i2s));
  i2s_event_callbacks_t callbacks = {};
  callbacks.on_recv_q_ovf = on_rx_overflow;
  ESP_ERROR_CHECK(i2s_channel_register_event_callback(rx_channel, &callbacks, &rx_overflow));
  ESP_ERROR_CHECK(xTaskCreate(bridge_task, "capture bridge", 4096, nullptr, 5, nullptr) == pdPASS
                      ? ESP_OK : ESP_ERR_NO_MEM);
}

}  // namespace sat1_capture

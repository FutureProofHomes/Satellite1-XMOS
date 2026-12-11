#!/usr/bin/env bash
set -euo pipefail

apt_command=(apt-get)
if (( EUID != 0 )); then
    apt_command=(sudo "${apt_command[@]}")
fi

"${apt_command[@]}" update
"${apt_command[@]}" install -y \
    build-essential cmake git pkg-config python3-venv libusb-1.0-0-dev \
    podman uidmap fuse-overlayfs slirp4netns \
    dfu-util alsa-utils ffmpeg

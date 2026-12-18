#!/usr/bin/env python3
"""Record the Satellite1 ESP32 bridge as a six-channel PCM WAV."""

import argparse
from contextlib import contextmanager, ExitStack
import math
import os
from pathlib import Path
import select
import socket
import struct
import sys
import tempfile
import time
import wave


RATE = 16000
TCP_PORT = 6054
TCP_TOKEN_ENV = "SAT1_CAPTURE_TOKEN"
BLOCK_FRAMES = 240
FRAME = struct.Struct("<6I")
BLOCK_BYTES = BLOCK_FRAMES * FRAME.size
PLAYBACK_BYTES = BLOCK_FRAMES * 4
PLAYBACK_QUEUE_BLOCKS = 3
REFERENCE_MARKER = 0xA000
SEQUENCE_MASK = 0x0FFF
STARTUP_FRAMES = RATE * 2


class CaptureError(Exception):
    pass


class UsbTerminal:
    def __init__(self, fd, timeout):
        self.fd = fd
        self.timeout = timeout

    def read(self, count):
        data = bytearray()
        deadline = time.monotonic() + self.timeout
        while len(data) < count:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not select.select([self.fd], [], [], remaining)[0]:
                break
            chunk = os.read(self.fd, count - len(data))
            if not chunk:
                raise CaptureError("ESP32 USB disconnected")
            data.extend(chunk)
        return data

    def write(self, data):
        pending = memoryview(data)
        deadline = time.monotonic() + 2
        while pending:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not select.select([], [self.fd], [], remaining)[1]:
                raise CaptureError("Timed out writing to the ESP32")
            pending = pending[os.write(self.fd, pending):]


@contextmanager
def open_usb_terminal(path, timeout):
    import fcntl
    import termios
    import tty

    fd = os.open(path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        tty.setraw(fd)
        settings = termios.tcgetattr(fd)
        # The ESP32-S3 USB Serial/JTAG block uses DTR/RTS for reset. Do not
        # toggle those lines, including when closing this file descriptor.
        settings[2] &= ~termios.HUPCL
        termios.tcsetattr(fd, termios.TCSAFLUSH, settings)
        yield UsbTerminal(fd, timeout)
    finally:
        os.close(fd)


class TcpConnection:
    def __init__(self, sock, timeout):
        self.sock = sock
        self.timeout = timeout

    def read(self, count):
        data = bytearray()
        deadline = time.monotonic() + self.timeout
        while len(data) < count:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            self.sock.settimeout(remaining)
            try:
                chunk = self.sock.recv(count - len(data))
            except TimeoutError:
                break
            if not chunk:
                raise CaptureError("ESP32 TCP connection closed during capture")
            data.extend(chunk)
        return data

    def write(self, data):
        self.sock.settimeout(self.timeout)
        try:
            self.sock.sendall(data)
        except TimeoutError as error:
            raise CaptureError("Timed out writing to the ESP32 over TCP") from error


@contextmanager
def open_tcp_connection(host, port, token, timeout=2):
    if len(token) != 64 or any(char not in "0123456789abcdef" for char in token):
        raise CaptureError(f"Set {TCP_TOKEN_ENV} to the capture token (64 lowercase hex characters)")
    with socket.create_connection((host, port), timeout=timeout) as sock:
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        connection = TcpConnection(sock, timeout)
        connection.write(token.encode("ascii"))
        if read_exact(connection, 8) != b"SAT1AUTH":
            raise CaptureError("ESP32 rejected the TCP capture token")
        yield connection


def frame_tag(data, offset):
    return (data[offset + 16] << 8) | data[offset + 20]


class CaptureDecoder:
    def __init__(self):
        self.pending = b""
        self.next_sequence = None

    def decode(self, block):
        data = self.pending + block
        if self.next_sequence is None:
            # I2S starts on a stereo boundary, which can be any of the three
            # pairs in a capture frame. Require a run of eight tagged frames.
            sync_count = 8
            for offset in range(0, len(data) - sync_count * FRAME.size + 1, 8):
                tag = frame_tag(data, offset)
                if tag & 0xF000 != REFERENCE_MARKER:
                    continue
                sequence = tag & SEQUENCE_MASK
                if all(
                    frame_tag(data, offset + index * FRAME.size)
                    == (REFERENCE_MARKER | ((sequence + index) & SEQUENCE_MASK))
                    for index in range(1, sync_count)
                ):
                    data = data[offset:]
                    self.next_sequence = sequence
                    break
            else:
                # Preserve candidate frames that may span a block boundary.
                self.pending = data[-(sync_count - 1) * FRAME.size:]
                return b""

        complete = len(data) - len(data) % FRAME.size
        result = bytearray(complete)
        for offset in range(0, complete, FRAME.size):
            mic0, mic1, mic2, mic3, left, right = FRAME.unpack_from(data, offset)
            if frame_tag(data, offset) != (REFERENCE_MARKER | self.next_sequence):
                raise CaptureError("I2S capture lost alignment or samples; retry the recording")
            FRAME.pack_into(result, offset, mic0, mic1, mic2, mic3, left & 0xFFFFFF00, right & 0xFFFFFF00)
            self.next_sequence = (self.next_sequence + 1) & SEQUENCE_MASK
        self.pending = data[complete:]
        return result


def read_exact(connection, count):
    data = connection.read(count)
    if len(data) != count:
        raise CaptureError("Timed out reading the ESP32 capture bridge")
    return data


def read_capture_block(connection):
    block = read_exact(connection, BLOCK_BYTES)
    if block.startswith(b"SAT1ERR!"):
        error = block[8:].split(b"\0", 1)[0].decode("ascii", errors="replace")
        raise CaptureError(error)
    return block


def send_playback(connection, playback, queued_frames):
    audio = playback.readframes(BLOCK_FRAMES) if playback and queued_frames >= STARTUP_FRAMES else b""
    connection.write(b"P" + audio.ljust(PLAYBACK_BYTES, b"\x00"))


def record(connection, output, frames, playback, digital_playback=False):
    decoder = CaptureDecoder()
    if digital_playback:
        connection.write(b"SAT1DIG1")
    else:
        connection.write(b"SAT1PLY1" if playback else b"SAT1REC1")
    reply = read_exact(connection, 8)
    if reply == b"SAT1BUSY":
        raise CaptureError("ESP32 is already capturing or flashing; retry when it is idle")
    if reply == b"SAT1PCM0":
        print("Speaker amplifier did not start; recording microphones and digital references.", file=sys.stderr)
    elif reply != b"SAT1PCM1":
        raise CaptureError("ESP32 did not start the capture bridge")

    # Keep several replies in flight to absorb transport latency.
    # The three packets also fit in the ESP32's USB RX ring.
    for index in range(PLAYBACK_QUEUE_BLOCKS):
        send_playback(connection, playback, index * BLOCK_FRAMES)
    queued_frames = PLAYBACK_QUEUE_BLOCKS * BLOCK_FRAMES
    written = 0
    for block_index in range(math.ceil(frames / BLOCK_FRAMES) + math.ceil(STARTUP_FRAMES / BLOCK_FRAMES) + 2):
        decoded = decoder.decode(read_capture_block(connection))
        samples = decoded[:(frames - written) * FRAME.size]
        output.writeframesraw(samples)
        written += len(samples) // FRAME.size
        if written == frames:
            connection.write(b"Q")
            for _ in range(PLAYBACK_QUEUE_BLOCKS):
                read_capture_block(connection)
            if read_exact(connection, 8) != b"SAT1END1":
                raise CaptureError("ESP32 did not confirm the end of capture")
            return
        if not written and block_index * BLOCK_FRAMES >= STARTUP_FRAMES:
            raise CaptureError("No framed audio from XMOS; check that the capture image is running")
        send_playback(connection, playback, queued_frames)
        queued_frames += BLOCK_FRAMES
    raise CaptureError("Recording ended before the requested frame count")


def capture_to_file(connection, options):
    if not math.isfinite(options.seconds) or not 1 <= options.seconds <= 3600:
        raise CaptureError("--seconds must be between 1 and 3600")
    frames = round(options.seconds * RATE)
    output = options.output
    if options.digital_playback and not options.playback:
        raise CaptureError("--digital-playback requires --playback")
    if output.exists():
        raise CaptureError(f"Output already exists: {output}")

    with ExitStack() as stack:
        playback = stack.enter_context(wave.open(str(options.playback), "rb")) if options.playback else None
        if playback:
            if (playback.getnchannels(), playback.getsampwidth(), playback.getframerate()) != (2, 2, RATE):
                raise CaptureError("Playback must be stereo 16 kHz signed 16-bit PCM WAV")
            if frames < 2 * STARTUP_FRAMES + playback.getnframes():
                raise CaptureError("Allow two seconds of silence before and after the playback clip")

        with tempfile.NamedTemporaryFile(dir=output.parent) as temp:
            with wave.open(temp, "wb") as wav:
                wav.setparams((6, 4, RATE, 0, "NONE", "not compressed"))
                record(connection, wav, frames, playback, options.digital_playback)
            temp.flush()
            os.link(temp.name, output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    transport = parser.add_mutually_exclusive_group()
    transport.add_argument("--port", default="/dev/ttyACM0", help="ESP32 USB serial device")
    transport.add_argument("--host", help=f"ESP32 Wi-Fi host; reads the token from {TCP_TOKEN_ENV}")
    parser.add_argument("--tcp-port", type=int, help=f"TCP capture port (default {TCP_PORT})")
    commands = parser.add_subparsers(dest="command", required=True)
    capture = commands.add_parser("record")
    capture.add_argument("output", type=Path)
    capture.add_argument("--seconds", type=float, default=30)
    capture.add_argument("--playback", type=Path)
    capture.add_argument("--digital-playback", action="store_true", help="Send playback without enabling the amplifier")
    commands.add_parser("flash-xmos", help="Write the XMOS factory image embedded in the ESP32 bridge")
    options = parser.parse_args()
    if options.host == "":
        parser.error("--host requires a hostname or IP address")
    if options.host and options.command == "flash-xmos":
        parser.error("flash-xmos requires USB; use --port instead of --host")
    if options.tcp_port is not None and (not options.host or not 1 <= options.tcp_port <= 65535):
        parser.error("--tcp-port requires --host and a port between 1 and 65535")

    try:
        if options.host:
            session = open_tcp_connection(options.host, options.tcp_port or TCP_PORT, os.getenv(TCP_TOKEN_ENV, ""))
        else:
            session = open_usb_terminal(options.port, 120 if options.command == "flash-xmos" else 2)
        with session as connection:
            if options.command == "flash-xmos":
                connection.write(b"SAT1FLS1")
                reply = read_exact(connection, 8)
                if reply == b"SAT1BUSY":
                    raise CaptureError("ESP32 is already capturing or flashing; retry when it is idle")
                if reply != b"SAT1OK01":
                    raise CaptureError("The bridge could not flash or verify the embedded XMOS image")
                print("XMOS capture image flashed and verified.")
            else:
                capture_to_file(connection, options)
                print(f"Recorded {options.output}")
    except (OSError, EOFError, wave.Error, CaptureError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()

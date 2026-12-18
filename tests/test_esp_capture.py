import os
from pathlib import Path
import socket
import struct
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
import wave

import pytest


RECORDER = Path(__file__).resolve().parents[1] / "tools/esp_capture/record.py"
TOKEN = "a" * 64
FRAMES = 240
FRAME = struct.Struct("<6I")


def serve_capture(listener, command, failure):
    sock, _ = listener.accept()
    with sock, sock.makefile("rb") as incoming:
        sock.settimeout(4)
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        assert incoming.read(64) == TOKEN.encode("ascii")
        if failure == "denied":
            sock.sendall(b"SAT1DENY")
            return
        sock.sendall(b"SAT")
        sock.sendall(b"1AUTH")
        assert incoming.read(8) == command
        sock.sendall(b"SAT1PCM1")

        frame_index = 0
        playback = bytearray()
        while True:
            data = bytearray()
            for index in range(frame_index, frame_index + FRAMES):
                tag = 0xA000 | (index & 0xFFF)
                data += FRAME.pack(1, 2, 3, 4, 0x100 | (tag >> 8), 0x200 | (tag & 0xFF))
            frame_index += FRAMES
            if failure == "disconnect" and frame_index == 2 * FRAMES:
                sock.sendall(data[:55])
                sock.shutdown(socket.SHUT_WR)
                incoming.read()
                return
            if failure == "gap" and frame_index == 2 * FRAMES:
                data[20] ^= 1
                sock.sendall(data)
                # Leave the TCP stream open until the recorder rejects the bad block.
                while incoming.read(1):
                    pass
                return
            sock.sendall(data[:55])
            sock.sendall(data[55:])
            reply = incoming.read(1)
            if reply == b"Q":
                sock.sendall(b"SAT1END1")
                return playback
            assert reply == b"P"
            block = incoming.read(FRAMES * 4)
            assert len(block) == FRAMES * 4
            playback += block


def run_capture(output, extra=(), command=b"SAT1REC1", failure=None):
    with socket.socket() as listener, ThreadPoolExecutor(max_workers=1) as pool:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        listener.settimeout(4)
        server = pool.submit(serve_capture, listener, command, failure)
        result = subprocess.run(
            [sys.executable, RECORDER, "--host", "127.0.0.1", "--tcp-port", str(listener.getsockname()[1]),
             "record", output, *extra],
            env={**os.environ, "SAT1_CAPTURE_TOKEN": TOKEN}, capture_output=True, text=True, timeout=10,
        )
        return result, server.result()


def test_tcp_capture_with_playback(tmp_path):
    output = tmp_path / "capture.wav"
    stimulus = tmp_path / "playback.wav"
    audio = b"\x23\x01\x56\x04" * FRAMES
    with wave.open(str(stimulus), "wb") as wav:
        wav.setparams((2, 2, 16000, 0, "NONE", "not compressed"))
        wav.writeframes(audio)

    result, playback = run_capture(
        output, ("--seconds", "5", "--playback", stimulus, "--digital-playback"), b"SAT1DIG1"
    )
    assert result.returncode == 0, result.stderr
    assert playback[:32000 * 4] == b"\0" * (32000 * 4)
    assert audio in playback
    with wave.open(str(output), "rb") as wav:
        assert wav.getparams()[:4] == (6, 4, 16000, 80000)
        assert wav.readframes(80000) == FRAME.pack(1, 2, 3, 4, 0x100, 0x200) * 80000


@pytest.mark.parametrize(("failure", "message"), [
    ("denied", "ESP32 rejected the TCP capture token"),
    ("disconnect", "TCP connection closed"),
    ("gap", "I2S capture lost alignment or samples"),
])
def test_tcp_failed_capture_does_not_publish_wav(tmp_path, failure, message):
    output = tmp_path / "capture.wav"
    result, _ = run_capture(output, ("--seconds", "1"), failure=failure)
    assert result.returncode == 1
    assert message in result.stderr
    assert not output.exists()

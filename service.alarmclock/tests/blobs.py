"""Hand-built minimal files for the upload validators (header bytes only, padded to the 64-byte minimum)."""
from __future__ import annotations

import struct


def pad(data: bytes, size: int = 100) -> bytes:
    return data + bytes((i * 7) % 251 for i in range(max(size - len(data), 0)))


def wav(tag=1, channels=1, rate=8000, bits=16, size=100, before=b"") -> bytes:
    fmt = b"fmt " + struct.pack("<IHHIIHH", 16, tag, channels, rate, rate * channels * bits // 8, channels * bits // 8, bits)
    body = b"WAVE" + before + fmt + b"data" + struct.pack("<I", 8)
    return pad(b"RIFF" + struct.pack("<I", len(body)) + body, size)


def mp3_id3(size=100) -> bytes:
    return pad(b"ID3\x04\x00\x00\x00\x00\x00\x0a", size)


def mp3_sync(size=100) -> bytes:
    return pad(b"\xff\xfb\x90\x00", size)


def png(width=64, height=48, size=100) -> bytes:
    ihdr = struct.pack(">II", width, height) + b"\x08\x06\x00\x00\x00"
    return pad(b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + ihdr + b"\0\0\0\0", size)


def jpeg(width=64, height=48, before=b"", ncomp=3, size=100) -> bytes:
    app = b"\xff\xe0" + struct.pack(">H", 16) + b"JFIF\0" + b"\x01\x01\0\0\x01\0\x01\0\0"
    sof = b"\xff\xc0" + struct.pack(">HBHHB", 8 + 3 * ncomp, 8, height, width, ncomp) + b"\x01\x22\x00" * ncomp
    return pad(b"\xff\xd8" + app + before + sof, size)


def webp_vp8(width=64, height=48, size=100) -> bytes:
    frame = b"\x10\x00\x00" + b"\x9d\x01\x2a" + struct.pack("<HH", width, height)
    return pad(b"RIFF" + struct.pack("<I", 100) + b"WEBPVP8 " + struct.pack("<I", len(frame)) + frame, size)


def webp_vp8l(width=64, height=48, size=100) -> bytes:
    bits = (width - 1) | ((height - 1) << 14)
    return pad(b"RIFF" + struct.pack("<I", 100) + b"WEBPVP8L" + struct.pack("<I", 5) + b"\x2f" + struct.pack("<I", bits),
               size)


def chunk(fourcc: bytes, payload: bytes) -> bytes:
    return fourcc + struct.pack("<I", len(payload)) + payload + (b"\0" if len(payload) & 1 else b"")


def vp8l_chunk(width, height) -> bytes:
    return chunk(b"VP8L", b"\x2f" + struct.pack("<I", (width - 1) | ((height - 1) << 14)) + b"\0" * 5)


def vp8_chunk(width, height) -> bytes:
    return chunk(b"VP8 ", b"\x10\x00\x00" + b"\x9d\x01\x2a" + struct.pack("<HH", width, height) + b"\0" * 4)


def webp_vp8x(width=64, height=48, inner=None, flags=0, before=b"", size=100) -> bytes:
    """VP8X wrapper: `before` chunks (ICCP, ALPH, ...) then `inner` (default: a VP8L bitstream of the canvas size)."""
    canvas = (width - 1).to_bytes(3, "little") + (height - 1).to_bytes(3, "little")
    body = b"WEBP" + chunk(b"VP8X", bytes([flags]) + b"\0\0\0" + canvas) + before
    body += inner if inner is not None else vp8l_chunk(min(width, 16384), min(height, 16384))
    return pad(b"RIFF" + struct.pack("<I", len(body)) + body, size)

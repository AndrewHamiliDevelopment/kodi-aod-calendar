"""Uploaded images for the custom AOD mode, on top of BlobStore (SPEC: custom mode, images).

Only PNG, JPEG and WebP are accepted. The magic bytes are checked, then the header is parsed (before the file is
committed) for the pixel size, because Kodi decodes an image at full resolution: a small file can be a huge bitmap.
Limits: at least 64 bytes; `MAX_IMAGE_SIDE` = 4096 pixels per side, `MAX_IMAGE_PIXELS` = 4096 * 4096 in total; width or
height 0 is refused too (422 `too_many_pixels`); a header that cannot be parsed is 422 `bad_image`. PNG reads IHDR
(first chunk); WebP reads the `VP8 `, `VP8L` or `VP8X` header; JPEG scans the marker segments for an SOF0/1/2 within
the first 64 KiB (no SOF there, or inconsistent segment lengths, is rejected). The store lives in `<data_dir>/media/`.

Two processes use it: the service (uploads, via the web server) and the AOD script (the renderer resolves a layer's
`src` id to a file path). `path_for` is the renderer's accessor: it looks at the file system on every call and never
trusts an in-memory index, so an image uploaded while the window is open is found, and a missing one is not
remembered. Pure Python, no Kodi modules.
"""
from __future__ import annotations

import os
import re
from typing import Any, Optional

from resources.lib.blobstore import BlobError, BlobStore

MAX_IMAGE_BYTES = 5 * 1024 * 1024
MAX_TOTAL_MEDIA_BYTES = 50 * 1024 * 1024
MAX_IMAGE_SIDE = 4096
MAX_IMAGE_PIXELS = 4096 * 4096        # 16_777_216: a full-size 4096x4096 image is still accepted
MIN_IMAGE_BYTES = 64
IMAGE_HEAD_BYTES = 64 * 1024          # how far a JPEG is scanned for its SOF marker

MEDIA_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")     # what a layer's `src` may look like (the API's rule)
_STORED_ID_RE = re.compile(r"[0-9a-f]{32}")          # what the store generates


def png_check(head: bytes) -> bool:
    return head[:4] == b"\x89PNG"


def jpeg_check(head: bytes) -> bool:
    return head[:3] == b"\xff\xd8\xff"


def webp_check(head: bytes) -> bool:
    return len(head) >= 12 and head[0:4] == b"RIFF" and head[8:12] == b"WEBP"


KINDS = {".png": png_check, ".jpg": jpeg_check, ".jpeg": jpeg_check, ".webp": webp_check}

_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def _bad_image(message: str) -> BlobError:
    return BlobError("bad_image", message)


def _check_size(width: int, height: int) -> None:
    if width < 1 or height < 1 or width > MAX_IMAGE_SIDE or height > MAX_IMAGE_SIDE or width * height > MAX_IMAGE_PIXELS:
        raise BlobError("too_many_pixels", "image dimensions are outside the supported range")


def _le(data: bytes, start: int, count: int) -> int:
    return int.from_bytes(data[start:start + count], "little")


def png_size(head: bytes) -> "tuple":
    if len(head) < 24 or head[:8] != _PNG_SIGNATURE or head[8:12] != b"\x00\x00\x00\x0d" or head[12:16] != b"IHDR":
        raise _bad_image("not a valid PNG header")
    return int.from_bytes(head[16:20], "big"), int.from_bytes(head[20:24], "big")


def webp_size(head: bytes) -> "tuple":
    if len(head) < 30 or head[:4] != b"RIFF" or head[8:12] != b"WEBP":
        raise _bad_image("not a valid WebP header")
    kind = head[12:16]
    if kind == b"VP8 ":
        if head[23:26] != b"\x9d\x01\x2a":
            raise _bad_image("not a valid WebP header")
        return _le(head, 26, 2) & 0x3FFF, _le(head, 28, 2) & 0x3FFF
    if kind == b"VP8L":
        if head[20] != 0x2F:
            raise _bad_image("not a valid WebP header")
        bits = _le(head, 21, 4)
        return (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1
    if kind == b"VP8X":
        return _le(head, 24, 3) + 1, _le(head, 27, 3) + 1
    raise _bad_image("unsupported WebP variant")


_SOF_SUPPORTED = (0xC0, 0xC1, 0xC2)
_SOF_OTHER = (0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF)


def jpeg_size(head: bytes) -> "tuple":
    """Walk the marker segments of `head` (at most IMAGE_HEAD_BYTES) up to the first SOF0/1/2."""
    if head[:3] != b"\xff\xd8\xff":
        raise _bad_image("not a valid JPEG header")
    pos, end = 2, len(head)
    while pos + 4 <= end:
        if head[pos] != 0xFF:
            raise _bad_image("JPEG marker expected")
        marker = head[pos + 1]
        if marker == 0xFF:                    # fill byte
            pos += 1
            continue
        if marker == 0x01 or 0xD0 <= marker <= 0xD8:   # standalone markers carry no length
            pos += 2
            continue
        if marker in (0xD9, 0xDA, 0x00):      # EOI or scan data before any frame header
            raise _bad_image("no JPEG frame header")
        length = int.from_bytes(head[pos + 2:pos + 4], "big")
        if length < 2:
            raise _bad_image("inconsistent JPEG segment length")
        if marker in _SOF_SUPPORTED:
            if length < 11 or pos + 2 + length > end or length != 8 + 3 * head[pos + 9]:
                raise _bad_image("inconsistent JPEG frame header")
            return int.from_bytes(head[pos + 7:pos + 9], "big"), int.from_bytes(head[pos + 5:pos + 7], "big")
        if marker in _SOF_OTHER:
            raise _bad_image("unsupported JPEG type")
        pos += 2 + length
    raise _bad_image("no JPEG frame header in the first %d bytes" % IMAGE_HEAD_BYTES)


def _validator(sizer):
    def validate(head: bytes) -> None:
        _check_size(*sizer(head))
    return validate


VALIDATORS = {".png": _validator(png_size), ".jpg": _validator(jpeg_size), ".jpeg": _validator(jpeg_size),
              ".webp": _validator(webp_size)}


class Media(BlobStore):
    def __init__(self, data_dir: str) -> None:
        super().__init__(os.path.join(data_dir, "media"), KINDS, MAX_IMAGE_BYTES, MAX_TOTAL_MEDIA_BYTES,
                         validators=VALIDATORS, head_bytes=IMAGE_HEAD_BYTES, min_file_bytes=MIN_IMAGE_BYTES)

    def path_for(self, media_id: Any) -> Optional[str]:
        """The stored file of an image id, or None (unknown, unsafe, not in the index, vanished, or a symlink)."""
        if not isinstance(media_id, str) or MEDIA_ID_RE.fullmatch(media_id) is None:
            return None
        if _STORED_ID_RE.fullmatch(media_id) is None:
            return None
        return self.indexed_path(media_id)       # listed in the index on disk (never an orphan) and a real file

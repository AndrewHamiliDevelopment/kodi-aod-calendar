"""Uploaded images for the custom AOD mode, on top of BlobStore (SPEC: custom mode, images).

Only PNG, JPEG and WebP are accepted and their magic bytes are checked. The store lives in `<data_dir>/media/`.

Two processes use it: the service (uploads, via the web server) and the AOD script (the renderer resolves a layer's
`src` id to a file path). `path_for` is the renderer's accessor: it looks at the file system on every call and never
trusts an in-memory index, so an image uploaded while the window is open is found, and a missing one is not
remembered. Pure Python, no Kodi modules.
"""
from __future__ import annotations

import os
import re
from typing import Any, Optional

from resources.lib.blobstore import BlobStore

MAX_IMAGE_BYTES = 5 * 1024 * 1024
MAX_TOTAL_MEDIA_BYTES = 50 * 1024 * 1024

MEDIA_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")     # what a layer's `src` may look like (the API's rule)
_STORED_ID_RE = re.compile(r"[0-9a-f]{32}")          # what the store generates


def png_check(head: bytes) -> bool:
    return head[:4] == b"\x89PNG"


def jpeg_check(head: bytes) -> bool:
    return head[:3] == b"\xff\xd8\xff"


def webp_check(head: bytes) -> bool:
    return len(head) >= 12 and head[0:4] == b"RIFF" and head[8:12] == b"WEBP"


KINDS = {".png": png_check, ".jpg": jpeg_check, ".jpeg": jpeg_check, ".webp": webp_check}


class Media(BlobStore):
    def __init__(self, data_dir: str) -> None:
        super().__init__(os.path.join(data_dir, "media"), KINDS, MAX_IMAGE_BYTES, MAX_TOTAL_MEDIA_BYTES)

    def path_for(self, media_id: Any) -> Optional[str]:
        """The stored file of an image id, or None (unknown, unsafe or vanished id, or a symlink)."""
        if not isinstance(media_id, str) or MEDIA_ID_RE.fullmatch(media_id) is None:
            return None
        if _STORED_ID_RE.fullmatch(media_id) is None:
            return None
        for ext in KINDS:
            candidate = os.path.join(self._dir, media_id + ext)
            if os.path.islink(candidate):
                return None
            if os.path.isfile(candidate):
                return candidate
        return None

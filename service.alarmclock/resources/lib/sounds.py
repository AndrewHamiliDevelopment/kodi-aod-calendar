"""Custom alarm sounds on top of BlobStore, plus the bundled default (SPEC: custom sounds).

Only .wav and .mp3 are accepted and the magic bytes are checked. Pure Python, no Kodi modules.
"""
from __future__ import annotations

import os
from typing import Any, BinaryIO, Dict, List, Optional

from resources.lib.blobstore import Blob, BlobError, BlobStore

MAX_SOUND_BYTES = 20 * 1024 * 1024
MAX_TOTAL_SOUND_BYTES = 100 * 1024 * 1024

DEFAULT_ID = "default"


def wav_check(head: bytes) -> bool:
    return len(head) >= 12 and head[0:4] == b"RIFF" and head[8:12] == b"WAVE"


def mp3_check(head: bytes) -> bool:
    return head[:3] == b"ID3" or (len(head) >= 2 and head[0] == 0xFF and head[1] & 0xE0 == 0xE0)


def _entry(blob: Blob) -> Dict[str, Any]:
    return {"id": blob.id, "name": blob.display_name, "builtin": False, "size": blob.size, "ext": blob.ext}


class Sounds:
    def __init__(self, data_dir: str, bundled_default: str) -> None:
        self._bundled = bundled_default
        self._store = BlobStore(os.path.join(data_dir, "sounds"),
                                {".wav": wav_check, ".mp3": mp3_check},
                                MAX_SOUND_BYTES, MAX_TOTAL_SOUND_BYTES)

    def _default_entry(self) -> Dict[str, Any]:
        try:
            size = os.path.getsize(self._bundled)
        except OSError:
            size = 0
        return {"id": DEFAULT_ID, "name": "Default alarm", "builtin": True, "size": size, "ext": ".wav"}

    def list(self) -> List[Dict[str, Any]]:
        return [self._default_entry()] + [_entry(b) for b in self._store.list()]

    def save(self, filename: str, stream: BinaryIO, length: int, display_name: Optional[str] = None) -> Dict[str, Any]:
        return _entry(self._store.save(filename, stream, length, display_name))

    def rename(self, sound_id: str, name: str) -> Dict[str, Any]:
        if sound_id == DEFAULT_ID:
            raise BlobError("builtin", "the default sound cannot be renamed")
        return _entry(self._store.rename(sound_id, name))

    def delete(self, sound_id: str) -> None:
        if sound_id == DEFAULT_ID:
            raise BlobError("builtin", "the default sound cannot be deleted")
        self._store.delete(sound_id)

    def file_path(self, sound_id: str) -> Optional[str]:
        if sound_id == DEFAULT_ID:
            return self._bundled
        return self._store.path(sound_id)

    def resolve(self, sound: Any) -> str:
        """An alarm's `sound` dict to a file path; the bundled default for anything missing or malformed."""
        if isinstance(sound, dict) and sound.get("type") == "custom":
            sound_id = sound.get("id")
            if isinstance(sound_id, str):
                path = self._store.path(sound_id)
                if path is not None:
                    return path
        return self._bundled

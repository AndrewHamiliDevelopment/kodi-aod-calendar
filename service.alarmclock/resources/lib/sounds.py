"""Custom alarm sounds on top of BlobStore, plus the bundled default (SPEC: custom sounds).

Only .wav and .mp3 are accepted. The magic bytes are checked (first 12 bytes), then the header structure: a
WAV needs a `fmt ` chunk of at least 16 bytes, found by walking the RIFF chunks within the first 64 KiB (broadcast and
editor files put JUNK, bext or LIST chunks first; a `data` chunk before `fmt ` is refused) (channels 1-8 and a sample rate of 1..192000; for PCM also 8/16/24/32 bits;
other format tags that Kodi can play are accepted), an MP3 an ID3v2 header of 10 bytes or a valid-looking MPEG frame
header (not a reserved version or layer, bitrate index not 0xF, sample-rate index not 3). Files under 64 bytes are
refused. Pure Python, no Kodi modules.
"""
from __future__ import annotations

import os
from typing import Any, BinaryIO, Dict, List, Optional, Set

from resources.lib import log
from resources.lib.blobstore import Blob, BlobError, BlobStore

MAX_SOUND_BYTES = 20 * 1024 * 1024
MAX_TOTAL_SOUND_BYTES = 100 * 1024 * 1024
MIN_SOUND_BYTES = 64
SOUND_HEAD_BYTES = 64 * 1024     # how far the WAV chunk walk looks for `fmt ` (JUNK, bext and LIST chunks come first)

DEFAULT_ID = "default"
MAX_REPORTED_SOUNDS = 64          # distinct unusable sound ids remembered for the once-only warning


def wav_check(head: bytes) -> bool:
    return len(head) >= 12 and head[0:4] == b"RIFF" and head[8:12] == b"WAVE"


def mp3_check(head: bytes) -> bool:
    return head[:3] == b"ID3" or (len(head) >= 2 and head[0] == 0xFF and head[1] & 0xE0 == 0xE0)


def _bad(message: str) -> BlobError:
    return BlobError("bad_audio", message)


def validate_wav(head: bytes) -> None:
    """Walk the RIFF chunks inside `head` (always forward, never past it) to the `fmt ` chunk; raise BlobError("bad_audio")
    when it is missing, comes after `data` or looks odd."""
    pos = 12
    while pos + 8 <= len(head):
        chunk_id, size = head[pos:pos + 4], int.from_bytes(head[pos + 4:pos + 8], "little")
        if chunk_id == b"data":
            raise _bad("the WAV data chunk comes before fmt")
        if chunk_id == b"fmt ":
            if size < 16 or pos + 8 + 16 > len(head):
                raise _bad("the WAV fmt chunk is too short")
            tag = int.from_bytes(head[pos + 8:pos + 10], "little")
            channels = int.from_bytes(head[pos + 10:pos + 12], "little")
            rate = int.from_bytes(head[pos + 12:pos + 16], "little")
            bits = int.from_bytes(head[pos + 22:pos + 24], "little")
            if not 1 <= channels <= 8 or not 1 <= rate <= 192000:
                raise _bad("the WAV format is not plausible")
            if tag == 1 and bits not in (8, 16, 24, 32):
                raise _bad("the WAV sample size is not supported")
            return
        pos += 8 + size + (size & 1)
    raise _bad("the WAV has no fmt chunk near its start")


def validate_mp3(head: bytes) -> None:
    if head[:3] == b"ID3":
        if len(head) < 10:
            raise _bad("the ID3 header is truncated")
        return
    if len(head) < 4 or head[0] != 0xFF or head[1] & 0xE0 != 0xE0:
        raise _bad("the MP3 frame header is invalid")
    version, layer = (head[1] >> 3) & 3, (head[1] >> 1) & 3
    if version == 1 or layer == 0 or head[2] >> 4 == 0xF or (head[2] >> 2) & 3 == 3:
        raise _bad("the MP3 frame header is invalid")


def _entry(blob: Blob) -> Dict[str, Any]:
    return {"id": blob.id, "name": blob.display_name, "builtin": False, "size": blob.size, "ext": blob.ext}


class Sounds:
    def __init__(self, data_dir: str, bundled_default: str) -> None:
        self._bundled = bundled_default
        self._reported: Set[str] = set()      # sound ids already warned about, forgotten once the sound works again
        self._store = BlobStore(os.path.join(data_dir, "sounds"),
                                {".wav": wav_check, ".mp3": mp3_check},
                                MAX_SOUND_BYTES, MAX_TOTAL_SOUND_BYTES,
                                validators={".wav": validate_wav, ".mp3": validate_mp3},
                                head_bytes=SOUND_HEAD_BYTES, min_file_bytes=MIN_SOUND_BYTES)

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

    @staticmethod
    def _unusable(path: str) -> Optional[str]:
        """Why a stored sound file cannot be played (the upload refuses files under MIN_SOUND_BYTES), else None."""
        try:
            size = os.path.getsize(path)
            if size < MIN_SOUND_BYTES:
                return "is empty or truncated (%d bytes)" % size
            with open(path, "rb") as handle:
                handle.read(1)
        except OSError as exc:
            return "cannot be read (%s)" % (exc.strerror or type(exc).__name__)
        return None

    def _report(self, key: str, problem: Optional[str]) -> None:
        """One WARNING per sound id (every ring and re-ring asks); forgotten when the sound works again."""
        if problem is None:
            self._reported.discard(key)
        elif key not in self._reported and len(self._reported) < MAX_REPORTED_SOUNDS:
            self._reported.add(key)
            log.warning("custom alarm sound %s %s, using the default sound instead", key, problem)

    def resolve(self, sound: Any) -> str:
        """An alarm's `sound` dict to a file path; the bundled default for anything missing, unusable or malformed.

        A custom sound that was deleted after the alarm was saved (no index entry, or the file is gone), or whose file
        is empty or unreadable, falls back to the bundled default with one WARNING; the alarm still rings.
        """
        if isinstance(sound, dict) and sound.get("type") == "custom":
            sound_id = sound.get("id")
            if isinstance(sound_id, str):
                key = sound_id[:64]
                path = self._store.path(sound_id)
                problem = "is missing" if path is None else self._unusable(path)
                self._report(key, problem)
                if problem is None:
                    return path
            else:
                self._report("(no id)", "has no valid id")
        return self._bundled

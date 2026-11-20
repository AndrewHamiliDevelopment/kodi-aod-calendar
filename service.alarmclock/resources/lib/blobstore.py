"""A small directory-backed store for uploaded files (custom sounds now, images later).

Uploads come from an untrusted LAN client, so nothing the client sends ever reaches a path: files are stored
as `<uuid4 hex><ext>` where the extension is a key of `kinds`, ids are validated before they touch the file
system, and the client's file name only becomes a sanitized display name. An upload is checked (extension,
length, quotas, magic bytes) before its body is read, is streamed into a `.part` temp file and is moved into
place only when complete, so a failed or interrupted upload leaves nothing behind.

Pure Python, no Kodi modules. Metadata lives in `<directory>/index.json` (written atomically).

A damaged index never costs the user their files: an `index.json` that cannot be read (garbage, empty, not an object,
a missing "blobs" list, or entries that are malformed) is renamed to `index.json.corrupt` (the three newest copies are
kept: `.corrupt`, `.corrupt.1`, `.corrupt.2`) and a provisional index is rebuilt from the blob files on disk (named
`<id><ext>`, a known extension, a passing magic check; shown as "Recovered <first 8 of the id>"). A missing index next
to blob files is treated the same way. The process that recovered never sweeps orphans (the next start, which loads the
provisional index successfully, does).
"""
from __future__ import annotations

import json
import os
import re
import tempfile
import threading
import time
import unicodedata
import uuid
from dataclasses import dataclass, replace
from typing import Any, BinaryIO, Callable, Dict, List, Optional

from resources.lib import log
from resources.lib.config import atomic_write_json

INDEX_NAME = "index.json"
CORRUPT_SUFFIX = ".corrupt"
KEEP_CORRUPT = 3
MAX_NAME_CHARS = 100
HEAD_BYTES = 16
CHUNK_BYTES = 64 * 1024
PART_GRACE_SECONDS = 600

_ID_RE = re.compile(r"^[0-9a-f]{32}$")


class BlobError(ValueError):
    """A refused blob operation. `code` is stable (the API layer maps it to an HTTP status)."""

    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(message or code)
        self.code = code


@dataclass(frozen=True)
class Blob:
    id: str
    display_name: str
    ext: str
    size: int


def _clean_name(name: Any) -> str:
    """Basename (both / and \\ separate), control and format characters removed, trimmed."""
    text = str(name).replace("\\", "/").rsplit("/", 1)[-1]
    text = "".join(c for c in text if unicodedata.category(c) not in ("Cc", "Cf"))
    return text.strip()


def clean_display_name(text: Any, limit: Optional[int] = MAX_NAME_CHARS) -> str:
    """A display name for the UI: basename, whitespace runs become one space, control and format characters
    (NUL, CR/LF, bidi overrides) are removed, trimmed and clipped to `limit` (None: not clipped). May be empty."""
    text = str(text).replace("\\", "/").rsplit("/", 1)[-1]
    text = "".join(" " if c.isspace() else c for c in text)
    text = "".join(c for c in text if unicodedata.category(c) not in ("Cc", "Cf"))
    text = " ".join(text.split())
    return text if limit is None else text[:limit].strip()


def _ext_of(name: str) -> str:
    dot = name.rfind(".")
    return name[dot:].lower() if dot >= 0 else ""


def _read_exact(stream: BinaryIO, count: int) -> bytes:
    """Read `count` bytes, looping over short reads (a socket-backed stream returns what one receive gave). Fewer
    bytes come back only at end of stream. OSError propagates."""
    buf = bytearray()
    while len(buf) < count:
        chunk = stream.read(count - len(buf))
        if not chunk:
            break
        buf += chunk
    return bytes(buf)


def _valid_id(blob_id: Any) -> bool:
    return isinstance(blob_id, str) and _ID_RE.match(blob_id) is not None


class BlobStore:
    """`kinds` maps an allowed extension to a cheap magic check over the first HEAD_BYTES bytes. Optional, all
    backward compatible: `validators` maps an extension to a structural check of the first `head_bytes` bytes (it raises
    `BlobError` with its own code, e.g. a malformed or oversized image); `min_file_bytes` refuses tiny files
    (`too_small`).

    One store object per directory per process is assumed (the service owns the store; other processes only read through
    `indexed_path`). The sweep on the first index load deletes index-less blobs only when the index was loaded
    successfully (not when it was missing next to blob files, corrupt or partly malformed: that load recovers instead,
    see the module docstring, and never sweeps), and `.part` files only when they are older than PART_GRACE_SECONDS, so an upload
    in flight (even from a second object) keeps its temp file."""

    def __init__(self, directory: str, kinds: Dict[str, Callable[[bytes], bool]],
                 max_file_bytes: int, max_total_bytes: int,
                 validators: Optional[Dict[str, Callable[[bytes], None]]] = None,
                 head_bytes: int = HEAD_BYTES, min_file_bytes: int = 1) -> None:
        self._dir = directory
        self._validators = dict(validators or {})
        self._head_bytes = max(int(head_bytes), HEAD_BYTES)
        self._min_file = max(int(min_file_bytes), 1)
        self._trusted = False  # the loaded index was read successfully (or there was nothing to read or recover)
        self._kinds = dict(kinds)
        self._max_file = max_file_bytes
        self._max_total = max_total_bytes
        self._lock = threading.RLock()
        self._blobs: Optional[List[Blob]] = None  # loaded on first use

    # --- index ---------------------------------------------------------------------------

    def _index_path(self) -> str:
        return os.path.join(self._dir, INDEX_NAME)

    def _file_path(self, blob: Blob) -> str:
        return os.path.join(self._dir, blob.id + blob.ext)

    def _entries(self) -> List[Blob]:
        if self._blobs is None:
            os.makedirs(self._dir, exist_ok=True)
            blobs, state, reason = self._read_index(quiet=True)
            self._trusted = state == "ok"
            if state == "partial" or state == "corrupt" or (state == "missing" and self._disk_candidates()):
                blobs = self._recover(blobs, state, reason)
                self._trusted = False  # this process found the damage: it never deletes an unindexed blob
            self._blobs = blobs
            self._sweep(blobs)
        return self._blobs

    def _load_index(self) -> List[Blob]:
        return self._read_index(quiet=False)[0]

    def _read_index(self, quiet: bool) -> "tuple":
        """(blobs, state, reason). `state` is "ok", "missing" (no index file), "corrupt" (unreadable or the wrong shape)
        or "partial" (readable, but some entries were malformed and dropped; `blobs` are the valid ones)."""
        path = self._index_path()
        try:
            with open(path, "r", encoding="utf-8") as fh:
                raw = json.load(fh)
        except FileNotFoundError:
            return [], "missing", ""
        except (OSError, ValueError) as exc:
            if not quiet:
                log.warning("blob index %s unreadable (%s); starting empty", path, exc)
            return [], "corrupt", "unreadable: %s" % exc
        items = raw.get("blobs") if isinstance(raw, dict) else None
        if not isinstance(items, list):
            if not quiet:
                log.warning("blob index %s has the wrong shape; starting empty", path)
            return [], "corrupt", "wrong shape"
        blobs = []  # type: List[Blob]
        dropped = 0
        for item in items:
            blob = self._parse_entry(item)
            if blob is None:
                dropped += 1
                if not quiet:
                    log.warning("dropping malformed blob index entry %r", item)
            else:
                blobs.append(blob)
        if dropped:
            return blobs, "partial", "%d malformed entr%s" % (dropped, "y" if dropped == 1 else "ies")
        return blobs, "ok", ""

    # --- recovery ------------------------------------------------------------------------

    def _disk_candidates(self) -> List[str]:
        """File names in the directory that look like a stored blob: `<id><allowed lower-case ext>`, a real file."""
        found = []  # type: List[str]
        try:
            names = sorted(os.listdir(self._dir))
        except OSError:
            return found
        for name in names:
            ext = _ext_of(name)
            if ext not in self._kinds or not name.endswith(ext) or not _valid_id(name[:-len(ext)]):
                continue
            path = os.path.join(self._dir, name)
            if os.path.isfile(path) and not os.path.islink(path):
                found.append(name)
        return found

    def _rotate_corrupt(self) -> str:
        """Move `index.json` to `index.json.corrupt`, shifting older copies to `.corrupt.1` / `.corrupt.2` and dropping
        the rest (at most KEEP_CORRUPT survive). Returns a short note for the log."""
        base = self._index_path() + CORRUPT_SUFFIX
        slots = [base] + ["%s.%d" % (base, i) for i in range(1, KEEP_CORRUPT)]
        prefix = INDEX_NAME + CORRUPT_SUFFIX + "."
        try:
            for name in os.listdir(self._dir):   # copies older than the kept slots
                tail = name[len(prefix):]
                if name.startswith(prefix) and tail.isdigit() and int(tail) >= KEEP_CORRUPT:
                    os.remove(os.path.join(self._dir, name))
        except OSError:
            pass
        try:
            for i in range(len(slots) - 1, 0, -1):
                if os.path.exists(slots[i - 1]):
                    os.replace(slots[i - 1], slots[i])
            os.replace(self._index_path(), slots[0])
            return os.path.basename(slots[0])
        except OSError as exc:
            return "not preserved (%s)" % exc

    def _recover(self, valid: List[Blob], state: str, reason: str) -> List[Blob]:
        """Rebuild the index after damage. Keeps the `valid` entries, adds every `<id><ext>` file the index does not list
        (magic check passed), saves the damaged index aside and writes the provisional index. Logs one warning."""
        known = {b.id + b.ext for b in valid}
        found = []  # type: List[tuple]
        unrecoverable = 0
        for name in self._disk_candidates():
            if name in known:
                continue
            ext = _ext_of(name)
            path = os.path.join(self._dir, name)
            try:
                st = os.stat(path)
                with open(path, "rb") as fh:
                    head = fh.read(HEAD_BYTES)
                ok = st.st_size >= self._min_file and bool(self._kinds[ext](head))
            except (OSError, ValueError, TypeError):
                ok = False
            if not ok:
                unrecoverable += 1
                continue
            found.append((st.st_mtime, name, Blob(name[:-len(ext)], "Recovered " + name[:8], ext, st.st_size)))
        found.sort(key=lambda t: (t[0], t[1]))
        recovered = valid + [t[2] for t in found]
        # The provisional index is written FIRST, to a temp name; only when that worked is the damaged index set aside
        # and the new one moved into place. A failed write (full or read-only disk) leaves the damaged index untouched,
        # so the next start tries again; the blobs stay listed in memory for this process (which never sweeps).
        provisional = self._index_path() + ".recovered"
        saved, problem = "", ""
        try:
            atomic_write_json(provisional, self._index_document(recovered))
        except Exception as exc:  # noqa: BLE001
            problem = "could not write the recovered index (%s); the damaged index is left as it is" % type(exc).__name__
        else:
            if state != "missing":
                saved = self._rotate_corrupt()
            try:
                os.replace(provisional, self._index_path())
            except OSError as exc:
                problem = "could not move the recovered index into place (%s)" % type(exc).__name__
                try:
                    os.remove(provisional)
                except OSError:
                    pass
        log.warning("blob store %s: index %s; recovered %d file(s) from disk, kept %d indexed entr%s, %d file(s) "
                    "unrecoverable; damaged index %s%s", os.path.basename(self._dir),
                    reason if state != "missing" else "is missing", len(found), len(valid),
                    "y" if len(valid) == 1 else "ies", unrecoverable, saved or "n/a",
                    "; " + problem if problem else "")
        return recovered

    def _sweep(self, blobs: List[Blob]) -> None:
        """Once per store object, when it first loads its index: remove `.part` files older than PART_GRACE_SECONDS and
        files of an allowed type that the index does not list (a crash between the rename and the index write). Orphans
        are only removed when the index was readable, so a damaged index can never cost the user their files. Only the owner of the
        store (the service) loads it this way; the AOD process reads through `indexed_path` and never sweeps."""
        known = {b.id + b.ext for b in blobs}
        removed = 0
        try:
            names = os.listdir(self._dir)
        except OSError:
            return
        for name in names:
            path = os.path.join(self._dir, name)
            orphan = (self._trusted and name not in known and name != INDEX_NAME and _ext_of(name) in self._kinds)
            stale = orphan or (name.endswith(".part") and self._older_than_grace(path))
            if not stale or os.path.isdir(path) and not os.path.islink(path):
                continue
            try:
                os.remove(path)
                removed += 1
            except OSError:
                pass
        if removed:
            log.info("blob store %s: removed %d leftover file(s)", os.path.basename(self._dir), removed)

    @staticmethod
    def _older_than_grace(path: str) -> bool:
        try:
            return time.time() - os.path.getmtime(path) >= PART_GRACE_SECONDS
        except OSError:
            return False

    def indexed_path(self, blob_id: Any) -> Optional[str]:
        """The file of a blob that is listed in the index on disk right now (read fresh: no cache, no sweep, safe to
        call from another process), or None. A symlink or a missing file is None."""
        if not _valid_id(blob_id):
            return None
        for blob in self._read_index(quiet=True)[0]:
            if blob.id == blob_id:
                path = self._file_path(blob)
                if os.path.isfile(path) and not os.path.islink(path):
                    return path
                return None
        return None

    def _parse_entry(self, item: Any) -> Optional[Blob]:
        if not isinstance(item, dict):
            return None
        blob_id, name, ext, size = (item.get(k) for k in ("id", "display_name", "ext", "size"))
        if not _valid_id(blob_id) or not isinstance(name, str) or ext not in self._kinds:
            return None
        if isinstance(size, bool) or not isinstance(size, int) or size < 0:
            return None
        return Blob(blob_id, name, ext, size)

    @staticmethod
    def _index_document(blobs: List[Blob]) -> dict:
        return {"blobs": [{"id": b.id, "display_name": b.display_name, "ext": b.ext, "size": b.size} for b in blobs]}

    def _write_index(self, blobs: List[Blob]) -> None:
        atomic_write_json(self._index_path(), self._index_document(blobs))

    def _present(self) -> List[Blob]:
        # a symlink planted in the store directory is never a blob (it could point anywhere)
        return [b for b in self._entries()
                if os.path.isfile(self._file_path(b)) and not os.path.islink(self._file_path(b))]

    def _used(self) -> int:
        return sum(b.size for b in self._present())

    # --- reads ---------------------------------------------------------------------------

    def used_bytes(self) -> int:
        with self._lock:
            return self._used()

    def list(self) -> List[Blob]:
        with self._lock:
            return self._present()

    def get(self, blob_id: str) -> Optional[Blob]:
        if not _valid_id(blob_id):
            return None
        with self._lock:
            for blob in self._present():
                if blob.id == blob_id:
                    return blob
        return None

    def path(self, blob_id: str) -> Optional[str]:
        with self._lock:
            blob = self.get(blob_id)
            return self._file_path(blob) if blob is not None else None

    # --- writes --------------------------------------------------------------------------

    def _display_name(self, cleaned: str, ext: str) -> str:
        """Cap at MAX_NAME_CHARS keeping the extension; an empty stem becomes "unnamed"."""
        stem = cleaned[:-len(ext)] if cleaned.lower().endswith(ext) else cleaned
        suffix = cleaned[len(stem):]
        stem = stem[:max(MAX_NAME_CHARS - len(suffix), 0)].strip()
        return (stem or "unnamed") + suffix

    def save(self, filename: str, stream: BinaryIO, length: int, display_name: Optional[str] = None) -> Blob:
        """Validate and store `length` bytes of `stream` (read in chunks of at most CHUNK_BYTES, never all at once).

        `filename` supplies the extension (and, by default, the display name, extension included). With
        `display_name` the name shown is that text, cleaned by `clean_display_name` ("unnamed" when empty)."""
        cleaned = _clean_name(filename)
        ext = _ext_of(cleaned)
        check = self._kinds.get(ext)
        if check is None:
            raise BlobError("bad_extension", "unsupported file type %r" % ext)
        if isinstance(length, bool) or not isinstance(length, int) or length < 1:
            raise BlobError("bad_length", "a positive Content-Length is required")
        if length < self._min_file:
            raise BlobError("too_small", "file is smaller than %d bytes" % self._min_file)
        if length > self._max_file:
            raise BlobError("too_large", "file exceeds %d bytes" % self._max_file)
        with self._lock:
            if self._used() + length > self._max_total:
                raise BlobError("quota", "storage quota of %d bytes exceeded" % self._max_total)
            os.makedirs(self._dir, exist_ok=True)

        # The head is read in a loop (a short read is normal on a socket) and only then judged: first the cheap magic
        # check on the first HEAD_BYTES, then the rest of the validation window and the structural check.
        try:
            head = _read_exact(stream, min(HEAD_BYTES, length))
            if len(head) < min(HEAD_BYTES, length):
                raise BlobError("incomplete", "upload ended early")
            if not check(head):
                raise BlobError("bad_magic", "file content does not match its extension")
            validate = self._validators.get(ext)
            if validate is not None:
                wanted = min(self._head_bytes, length)
                if wanted > len(head):
                    more = _read_exact(stream, wanted - len(head))
                    if len(more) < wanted - len(head):
                        raise BlobError("incomplete", "upload ended early")
                    head += more
                validate(head)
        except OSError:
            raise BlobError("incomplete", "upload was interrupted")

        blob_id = uuid.uuid4().hex
        fd, tmp = tempfile.mkstemp(dir=self._dir, suffix=".part")
        final = os.path.join(self._dir, blob_id + ext)
        placed = False
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(head)
                remaining = length - len(head)
                while remaining > 0:
                    try:
                        chunk = stream.read(min(CHUNK_BYTES, remaining))
                    except OSError:
                        raise BlobError("incomplete", "upload was interrupted")
                    if not chunk:
                        raise BlobError("incomplete", "upload ended early")
                    chunk = chunk[:remaining]
                    fh.write(chunk)
                    remaining -= len(chunk)
                fh.flush()
                os.fsync(fh.fileno())
            shown = self._display_name(cleaned, ext) if display_name is None else (
                clean_display_name(display_name) or "unnamed")
            blob = Blob(blob_id, shown, ext, length)
            with self._lock:
                if self._used() + length > self._max_total:  # another upload may have won meanwhile
                    raise BlobError("quota", "storage quota of %d bytes exceeded" % self._max_total)
                os.replace(tmp, final)
                placed = True
                entries = self._entries()
                self._write_index(entries + [blob])
                entries.append(blob)
            return blob
        except BaseException:
            for leftover in ((tmp, final) if placed else (tmp,)):
                try:
                    os.remove(leftover)
                except OSError:
                    pass
            raise

    def rename(self, blob_id: str, name: str) -> Blob:
        cleaned = clean_display_name(name)
        if not cleaned:
            raise BlobError("bad_name", "name is empty")
        with self._lock:
            entries = self._entries()
            for i, blob in enumerate(entries):
                if blob.id == blob_id and _valid_id(blob_id):
                    renamed = replace(blob, display_name=cleaned)
                    updated = entries[:i] + [renamed] + entries[i + 1:]
                    self._write_index(updated)
                    self._blobs = updated
                    return renamed
        raise BlobError("not_found", "no such file")

    def delete(self, blob_id: str) -> bool:
        if not _valid_id(blob_id):
            return False
        with self._lock:
            entries = self._entries()
            for i, blob in enumerate(entries):
                if blob.id == blob_id:
                    updated = entries[:i] + entries[i + 1:]
                    self._write_index(updated)
                    self._blobs = updated
                    try:
                        os.remove(self._file_path(blob))
                    except OSError:
                        pass
                    return True
        return False

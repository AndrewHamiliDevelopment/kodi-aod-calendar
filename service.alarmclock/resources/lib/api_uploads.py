"""REST routes for sound and image uploads (SPEC section 8: sounds and media).

Raw-body uploads (`PUT /api/sounds/{filename}`, `PUT /api/media/{filename}`), listing, renaming sounds, deleting
and serving the stored files. Hard rules (SPEC section 2): this module never touches the player; it only moves
bytes between the network and the stores. Previewing a sound is done by the browser fetching
`GET /api/sounds/{id}/file`; the add-on never plays it from these routes.

Upload rules:
 * `Content-Length` is required (411 from the server core, which also refuses chunked bodies) and the route's
   `max_body` is the store's file limit, so an oversize declared length is answered 413 by the core before a byte of the
   body is read and the connection is closed. `Content-Type` must be one of the route's types (415), compared
   case-insensitively without parameters; it is only a gate, the stored type always comes from the stored extension;
 * the URL's `{filename}` supplies the extension (allow-list, case-insensitive) and the display name only (the stem,
   control and format characters removed, whitespace collapsed, at most 100 characters); the file is stored as
   `<generated id>.<ext>` and the extension must agree with the magic bytes (else 422);
 * after the magic check the header is parsed before anything is committed (images: size limits, see `media.py`;
   sounds: WAV `fmt ` chunk, MP3 frame or ID3 header, see `sounds.py`); files under 64 bytes are refused;
 * the body is streamed by `BlobStore.save` in chunks of at most 64 KiB into a temp file in the store directory and moved
   into place only when complete, so a client that disconnects early leaves nothing and no index entry;
 * at most 2 uploads run at once across both routes; a third gets 429 `busy` with `Retry-After: 2`;
 * errors: 413 `too_large` / `quota_exceeded`, 422 (`bad_extension`, `bad_magic`, `bad_length`, `too_small`, `bad_image`,
   `too_many_pixels`, `bad_audio`, `bad_name`, `invalid`),
   400 `incomplete` (the body ended early or was too slow), 507 `storage_full` (the disk or quota of the device is full:
   ENOSPC or EDQUOT while writing). Messages never echo the client's file name or a path.

Serving: the Content-Type comes from the stored extension, `X-Content-Type-Options: nosniff`, `Content-Security-Policy:
default-src 'none'; sandbox` and `Content-Disposition: inline`; `Range` is handled by the server core's file response.
Both GET routes work as `<img>` / `<audio>` sources (the session cookie authenticates them). An id that is not
`[A-Za-z0-9_-]{1,64}`, is unknown, or whose file is a symlink is 404.

Deleting a sound or image that an alarm or the AOD config still references is allowed (the engine falls back to the
default sound, the renderer drops an unresolvable image): the answer is a plain 204 and no reference check is made.

`register_upload_routes` must run before the `ApiServer` is built (it snapshots the router). Pass the server a
`body_deadline` of about 300 seconds: its default (60 s) bounds the whole body read, and a 20 MB sound or 5 MB image on a
slow Wi-Fi link can take longer.
"""
from __future__ import annotations

import errno
import os
import threading
from typing import Any, Callable, Dict, Optional

from resources.lib import log
from resources.lib.blobstore import MAX_NAME_CHARS, Blob, BlobError, clean_display_name
from resources.lib.httpcore import HttpError, Request, Response, Router
from resources.lib.media import MAX_IMAGE_BYTES, MEDIA_ID_RE, Media
from resources.lib.sounds import DEFAULT_ID, MAX_SOUND_BYTES, Sounds

MAX_CONCURRENT_UPLOADS = 2
RETRY_AFTER = "2"
SOUND_CONTENT_TYPES = frozenset(("audio/mpeg", "audio/mp3", "audio/wav", "audio/x-wav", "audio/wave"))
IMAGE_CONTENT_TYPES = frozenset(("image/png", "image/jpeg", "image/webp"))
TYPE_BY_EXT = {".wav": "audio/wav", ".mp3": "audio/mpeg", ".png": "image/png", ".jpg": "image/jpeg",
               ".jpeg": "image/jpeg", ".webp": "image/webp"}
SOUND_EXTS = (".wav", ".mp3")
IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp")
FILE_HEADERS = {"Content-Security-Policy": "default-src 'none'; sandbox", "Content-Disposition": "inline"}

_MESSAGES = {
    "bad_extension": "Unsupported file type",
    "bad_magic": "The file content does not match its extension",
    "bad_length": "A non-empty body is required",
    "bad_name": "The name is empty",
    "too_small": "The file is too small to be valid",
    "bad_image": "The image header is invalid",
    "too_many_pixels": "The image dimensions are too large (at most 4096 pixels per side and 16 million in total)",
    "bad_audio": "The audio header is invalid",
    "too_large": "The file is too large",
    "quota": "Storage quota exceeded",
    "incomplete": "The upload was interrupted or too slow",
}


_VALIDATOR_CODES = ("bad_image", "bad_audio", "too_many_pixels")
_FULL_ERRNOS = frozenset(code for code in (errno.ENOSPC, getattr(errno, "EDQUOT", None)) if code is not None)
STORAGE_FULL_MESSAGE = "The storage of this device is full"


def _storage_error(exc: OSError) -> OSError:
    """A full disk (or exhausted quota) is 507 `storage_full` with a fixed message; any other OSError is the server's
    generic 500, so it is returned to be re-raised."""
    if exc.errno in _FULL_ERRNOS:
        log.warning("api: the upload store is full (errno %s)", exc.errno)
        return HttpError(507, "storage_full", STORAGE_FULL_MESSAGE)  # type: ignore[return-value]
    return exc


def _invalid(message: str) -> HttpError:
    return HttpError(422, "invalid", message)


def _blob_error(exc: ValueError) -> HttpError:
    """Map a store refusal (or any unexpected ValueError) to a 4xx without echoing client text."""
    code = exc.code if isinstance(exc, BlobError) else "invalid"
    if code == "too_large":
        return HttpError(413, "too_large", _MESSAGES[code])
    if code == "quota":
        return HttpError(413, "quota_exceeded", _MESSAGES[code])
    if code == "incomplete":
        return HttpError(400, "incomplete", _MESSAGES[code])
    if code == "not_found":
        return HttpError(404, "not_found", "Not found")
    if code == "builtin":
        return HttpError(409, "builtin", "The built-in sound cannot be changed")
    if code in _VALIDATOR_CODES:   # the validators' messages are fixed strings, never client text
        return HttpError(422, code, str(exc) or _MESSAGES[code])
    if code in _MESSAGES:
        return HttpError(422, code, _MESSAGES[code])
    log.warning("api: unexpected upload refusal %r", code)
    return _invalid("The file was refused")


def _not_found() -> HttpError:
    return HttpError(404, "not_found", "Not found")


def _entry(blob: Blob, builtin: bool = False, with_builtin: bool = True) -> Dict[str, Any]:
    out = {"id": blob.id, "name": blob.display_name, "size": blob.size}  # type: Dict[str, Any]
    if with_builtin:
        out["builtin"] = builtin
    out["type"] = TYPE_BY_EXT.get(blob.ext, "application/octet-stream")
    return out


def _sound_entry(raw: Dict[str, Any]) -> Dict[str, Any]:
    return {"id": raw["id"], "name": raw["name"], "size": raw["size"], "builtin": bool(raw["builtin"]),
            "type": TYPE_BY_EXT.get(raw.get("ext", ""), "application/octet-stream")}


def _split_filename(filename: Any, allowed: tuple) -> "tuple":
    """(display name, extension) from the URL's file name, or a 422."""
    if not isinstance(filename, str):
        raise _invalid("A file name is required")
    base = filename.replace("\\", "/").rsplit("/", 1)[-1]
    base = "".join(c for c in base if c.isprintable() or c.isspace())
    cleaned = clean_display_name(base, None)
    if not cleaned:
        raise _invalid("A file name is required")
    dot = cleaned.rfind(".")
    ext = cleaned[dot:].lower() if dot >= 0 else ""
    if ext not in allowed:
        raise HttpError(422, "bad_extension", _MESSAGES["bad_extension"])
    return clean_display_name(cleaned[:dot]) or "unnamed", ext


def _content_type(req: Request) -> str:
    return (req.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()


def register_upload_routes(router: Router, sounds: Sounds, media: Media) -> None:
    slots = threading.BoundedSemaphore(MAX_CONCURRENT_UPLOADS)

    def upload(req: Request, allowed_types: frozenset, exts: tuple, save: Callable[..., Any]) -> Any:
        if _content_type(req) not in allowed_types:
            raise HttpError(415, "unsupported_media_type", "Unsupported Content-Type")
        name, ext = _split_filename(req.params.get("filename"), exts)
        if not slots.acquire(False):
            raise HttpError(429, "busy", "Too many uploads at once; try again shortly", {"Retry-After": RETRY_AFTER})
        try:
            return save(name + ext, req.stream, req.content_length, name)
        except ValueError as exc:
            raise _blob_error(exc) from None
        except OSError as exc:
            raise _storage_error(exc) from None
        finally:
            slots.release()

    def served(path: Optional[str]) -> Response:
        if path is None:
            raise _not_found()
        ctype = TYPE_BY_EXT.get(os.path.splitext(path)[1].lower())
        if ctype is None:
            raise _not_found()
        return Response(file_path=path, content_type=ctype, headers=dict(FILE_HEADERS))

    def valid_id(value: Any) -> str:
        if not isinstance(value, str) or MEDIA_ID_RE.fullmatch(value) is None:
            raise _not_found()
        return value

    # sounds ---------------------------------------------------------------------------------------------

    def list_sounds(req: Request) -> Response:
        return Response(body=[_sound_entry(s) for s in sounds.list()])

    def put_sound(req: Request) -> Response:
        raw = upload(req, SOUND_CONTENT_TYPES, SOUND_EXTS, sounds.save)
        return Response(201, _sound_entry(raw))

    def get_sound_file(req: Request) -> Response:
        return served(sounds.file_path(valid_id(req.params["id"])))

    def patch_sound(req: Request) -> Response:
        sound_id = valid_id(req.params["id"])
        if sound_id == DEFAULT_ID:
            raise HttpError(409, "builtin", "The built-in sound cannot be changed")
        data = req.json()
        if not isinstance(data, dict):
            raise HttpError(400, "bad_json", "Request body must be a JSON object")
        unknown = sorted(str(k) for k in data if k != "name")
        if unknown:
            raise _invalid("%s: unknown field" % unknown[0][:40])
        name = data.get("name")
        if not isinstance(name, str):
            raise _invalid("name: must be a string")
        cleaned = clean_display_name(name, None)
        if not cleaned:
            raise _invalid("name: must not be empty")
        if len(cleaned) > MAX_NAME_CHARS:
            raise _invalid("name: at most %d characters" % MAX_NAME_CHARS)
        try:
            return Response(body=_sound_entry(sounds.rename(sound_id, cleaned)))
        except ValueError as exc:
            raise _blob_error(exc) from None
        except OSError as exc:
            raise _storage_error(exc) from None

    def delete_sound(req: Request) -> Response:
        sound_id = valid_id(req.params["id"])
        if sound_id == DEFAULT_ID:
            raise HttpError(409, "builtin", "The built-in sound cannot be changed")
        if sounds.file_path(sound_id) is None:
            raise _not_found()
        try:
            sounds.delete(sound_id)
        except ValueError as exc:
            raise _blob_error(exc) from None
        except OSError as exc:
            raise _storage_error(exc) from None
        return Response(204)

    # media ----------------------------------------------------------------------------------------------

    def list_media(req: Request) -> Response:
        return Response(body=[_entry(b, with_builtin=False) for b in media.list()])

    def put_media(req: Request) -> Response:
        blob = upload(req, IMAGE_CONTENT_TYPES, IMAGE_EXTS, media.save)
        return Response(201, _entry(blob, with_builtin=False))

    def get_media(req: Request) -> Response:
        return served(media.path(valid_id(req.params["id"])))

    def delete_media(req: Request) -> Response:
        if not media.delete(valid_id(req.params["id"])):
            raise _not_found()
        return Response(204)

    router.add("GET", "/api/sounds", list_sounds)
    router.add("PUT", "/api/sounds/{filename}", put_sound, max_body=MAX_SOUND_BYTES)
    router.add("GET", "/api/sounds/{id}/file", get_sound_file)
    router.add("PATCH", "/api/sounds/{id}", patch_sound)
    router.add("DELETE", "/api/sounds/{id}", delete_sound)
    router.add("GET", "/api/media", list_media)
    router.add("PUT", "/api/media/{filename}", put_media, max_body=MAX_IMAGE_BYTES)
    router.add("GET", "/api/media/{id}", get_media)
    router.add("DELETE", "/api/media/{id}", delete_media)

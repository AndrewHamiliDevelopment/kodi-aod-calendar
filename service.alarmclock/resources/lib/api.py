"""REST routes for state, alarms, display (AOD), playback options, music options and calendar feeds (SPEC section 8).

Thin handlers over `ConfigStore.update`, the alarm engine and the AOD port. Hard rules (SPEC section 2):
 * this module never touches the player or the volume. The one route that makes sound is
   `POST /api/alarms/{id}/test`, which asks the engine, and the engine goes through `Playback`'s gated take-over
   exactly like a scheduled alarm. `PlaybackReader` is used read-only (`is_playing`);
 * it imports nothing from Kodi, and `modes_custom.plan_controls` (pure) is the only AOD code it runs.

Conventions:
 * every body must be a JSON object (else 400 `bad_json`); a `ConfigError` becomes 422 `invalid` and its message
   (which starts with the dotted field path) is clipped to 200 characters, so a client value is never echoed in full;
 * `POST /api/alarms` generates the id on the server and rejects a client-supplied `id` with 422; `PUT
   /api/alarms/{id}` is a FULL REPLACE: `time` and at least one of `days` or `one_shot_date` are mandatory (422
   naming the missing field, so a partial body can never silently reset a schedule), every other omitted field falls
   back to its default, and the body `id`, when given, must equal the path id. POST fills every omitted field,
   schedule included, from `config.new_alarm`. Unknown alarm fields (also inside `volume` and `sound`) are 422, because the config
   validator would silently drop them;
 * `POST /api/alarms/{id}/test` answers 202 when the engine has ENTERED the ringing state (its take-over was
   requested); it does not mean the sound has started playing (a failed start is reported by the engine's own
   notification and log). 409 `already_ringing` when another alarm is active, 429 within 5 s for the same alarm;
 * the AOD port is best effort: `PUT /api/aod` has already saved the config when it calls the port, so a port that
   raises is logged and the answer stays 200; `POST /api/aod/open|close|preview` answer 502 `port_failed` when the port
   raises;
 * every JSON body needs `Content-Type: application/json` (else 415 `unsupported_media_type`, from `Request.json`);
 * `/api/state` `config_error` is the config problem without any directory (only file names and field messages);
 * `GET/PUT /api/music` are the three music options (`aod_during_music`, `music_show_now_playing`,
   `music_show_cover_art`) of the ADD-ON SETTINGS, read and written through `ApiDeps.settings` (the service's
   `SettingsPort`, a fresh Addon per call), under the same key names, so Kodi's settings dialog and the web UI edit
   one store. PUT replaces all three (all keys required, real booleans only, unknown keys 422); only values that
   changed are written; a failing write restores the ones already written and answers the generic 500. Without a
   settings port both routes answer 503 `unavailable`. They never touch the player or the config file;
 * the AOD routes accept bodies up to 256 KiB (custom layer sets, previews); every other route keeps 64 KiB;
 * the calendar feeds live in `aod.calendar.feeds` and are edited with `PUT /api/aod` (same 422 `invalid` answers, the
   message names the field, e.g. `aod.calendar.feeds[1].poll_minutes: must be between 15 and 1440`, and never the URL).
   A PUT whose `calendar` section omits `view` or `feeds` keeps the stored ones, so an editor that does not know the
   feeds cannot wipe them. `GET /api/calendar/status` and the two refresh routes (202, they only make a fetch due) go
   through `ApiDeps.calendar`; without one they answer 503 `unavailable`. A feed URL is a secret: no error message and
   no log line of this module contains it, and the preview sent to the TV carries no feed URL.

 * the Claude agent bridge settings live in the top-level `claude_bridge` section (not in `aod`, so `PUT /api/aod` can never
   touch them) and have their own routes: `GET /api/claude-bridge` (the settings without the token, `has_token`, and the
   poller's status), `PUT /api/claude-bridge` (a MERGE: only the fields sent change; `token` is write-only, omit it to keep
   the saved one, `clear_token: true` removes it; enabling needs a url and a token; a changed `url` needs the `token` sent
   again so the saved one is never sent to a new address; 422 messages name the field and never the token) and `POST
   /api/claude-bridge/test` (one real fetch with the saved or the given url and token; 200 with `ok` true or false, one test
   at a time (409) and at most one per 2 s (429)). The token is in no answer, no error message, no log line and not in `GET
   /api/state`. Without `ApiDeps.claude` the status is `null` and the test route answers 503 `unavailable`.

`register_routes` must run before the `ApiServer` is built (the server snapshots the router).
"""
from __future__ import annotations

import copy
import functools
import os
import re
import threading
import time
from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Any, Callable, Dict, Iterable, Optional, Set, Tuple

try:  # typing.Protocol exists from Python 3.8
    from typing import Protocol
except ImportError:  # pragma: no cover
    Protocol = object  # type: ignore

from resources.lib import bridge_model, config, log, scheduler
from resources.lib.aod import formats, modes_custom, templates
from resources.lib.aod.music_settings import DEFAULTS as MUSIC_DEFAULTS, MusicSettings
from resources.lib.config import ConfigError, ConfigStore
from resources.lib.engine import AlarmEngine
from resources.lib.httpcore import HttpError, Request, Response, Router
from resources.lib.playback import PlaybackReader

MAX_ALARMS = 50                 # the config validator has no cap of its own; this is the API's (creates only)
TEST_INTERVAL = 5.0             # seconds between two test alarms of the same alarm id
MESSAGE_MAX = 200               # longest error message returned for a validation failure
AOD_MAX_BODY = 262144
CLAUDE_FIELDS = frozenset(("enabled", "url", "token", "clear_token", "poll_seconds", "stale_after_seconds"))
CLAUDE_TEST_FIELDS = frozenset(("url", "token"))
CLAUDE_TEST_GAP = 2.0           # seconds between the end of one bridge check and the start of the next
ALARM_FIELDS = frozenset(config.new_alarm())
ALARM_NESTED = {"volume": frozenset(("start", "end", "ramp_seconds")), "sound": frozenset(("type", "id"))}
_MEDIA_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
_BUILTIN_PREFIX = modes_custom.BUILTIN_PREFIX


class AodPort(Protocol):
    def open(self) -> None: ...

    def close(self) -> None: ...

    def preview(self, aod_cfg: Optional[dict]) -> None: ...

    def config_changed(self) -> None: ...


class CalendarPort(Protocol):
    """The part of the calendar poller the routes use."""

    def status(self) -> list: ...

    def refresh(self, feed_id: Optional[str] = None) -> list: ...

    def config_changed(self) -> None: ...


class ClaudePort(Protocol):
    """The part of the Claude status poller the routes use."""

    def status(self) -> dict: ...

    def test(self, url: str, token: str) -> dict: ...

    def config_changed(self) -> None: ...


class MusicSettingsPort(Protocol):
    """The part of the service's SettingsPort the music routes use."""

    def get_bool(self, key: str, default: bool = False) -> bool: ...

    def set_bool(self, key: str, value: bool) -> None: ...


MUSIC_KEYS = MusicSettings.KEYS


@dataclass
class ApiDeps:
    store: ConfigStore
    engine: AlarmEngine
    aod: AodPort
    reader: PlaybackReader
    clock: Callable[[], float] = time.monotonic            # test-alarm rate limit
    now: Callable[[], datetime] = datetime.now             # default `now` of /api/aod/controls (naive local)
    settings: Optional[MusicSettingsPort] = None           # add-on settings for /api/music; None -> 503
    calendar: Optional[CalendarPort] = None                # the iCal feed poller for /api/calendar/*; None -> 503
    claude: Optional[ClaudePort] = None                    # the Claude status poller for /api/claude-bridge*; None -> no status, test 503


# --- small helpers ---------------------------------------------------------------------------------------

_PATH = re.compile(r"(?<![\w.])(?:[A-Za-z]:)?[\\/](?:[^\s'\"\\/:*?<>|]+[\\/])+")


_ADDON_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _known_directories(store: Any) -> Tuple[str, ...]:
    """The directories this process knows about: the one holding the config file and the add-on's own."""
    path = getattr(store, "_path", None)
    found = [os.path.dirname(os.path.abspath(path))] if isinstance(path, str) and path else []
    found.append(_ADDON_DIR)
    return tuple(found)


def _without_directories(text: Optional[str], known: Iterable[str] = ()) -> Optional[str]:
    """`text` with every absolute path reduced to its file name: an error such as `[Errno 13] Permission denied:
    '/storage/.kodi/userdata/.../config.json'` must not tell the browser where the data directory is.

    The known directories (the data directory and the add-on directory) are removed literally first, so a path with
    spaces or other characters the generic pattern stops at cannot leak; the pattern then catches any other path."""
    if text is None:
        return None
    out = str(text)
    for directory in sorted({d for d in known if isinstance(d, str) and d.strip("/\\")}, key=len, reverse=True):
        base = directory.rstrip("/\\")
        for variant in {base, base.replace("\\", "/"), base.replace("/", "\\")}:
            out = out.replace(variant + "/", "").replace(variant + "\\", "").replace(variant, "")
    return _PATH.sub("", out)


def _clip(text: Any) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= MESSAGE_MAX else text[:MESSAGE_MAX - 3] + "..."


def _invalid(message: Any) -> HttpError:
    return HttpError(422, "invalid", _clip(message))


def _body(req: Request) -> Dict[str, Any]:
    data = req.json()
    if not isinstance(data, dict):
        raise HttpError(400, "bad_json", "Request body must be a JSON object")
    return data


def _only(data: Dict[str, Any], allowed: Iterable[str], path: str = "") -> None:
    unknown = sorted(str(k) for k in data if k not in allowed)
    if unknown:
        raise _invalid("%s%s: unknown field" % (path, unknown[0]))


def _ok() -> Response:
    return Response(body={"ok": True})


def _mapped(handler: Callable[[Request], Response]) -> Callable[[Request], Response]:
    """The single place where a `ConfigError` turns into 422 (every other exception is the server's generic 500)."""
    @functools.wraps(handler)
    def wrapper(req: Request) -> Response:
        try:
            return handler(req)
        except ConfigError as exc:
            raise _invalid(exc) from None
    return wrapper


def _normalized_aod(value: Any) -> Dict[str, Any]:
    """Validate an aod section with the store's own validator (a copy; paths start with `aod.`)."""
    return config.validate({"aod": value})["aod"]


def _keep_calendar_extras(data: Any, current_aod: Dict[str, Any]) -> Any:
    """`PUT /api/aod` replaces the whole display section, but `aod.calendar.view` and `aod.calendar.feeds` are kept when
    the body leaves them out (a client written before the feeds existed must not erase them). A body that is not an
    object, or a `calendar` that is not an object, is returned unchanged (validation then rejects it)."""
    if not isinstance(data, dict):
        return data
    calendar = data.get("calendar", {})
    if not isinstance(calendar, dict):
        return data
    merged = dict(calendar)
    for key in ("view", "feeds"):
        if key not in merged:
            merged[key] = copy.deepcopy(current_aod["calendar"][key])
    out = dict(data)
    out["calendar"] = merged
    return out


def _public_config(cfg: Dict[str, Any]) -> Dict[str, Any]:
    """The config as the browser may see it: the Claude bridge token is write-only, so it is not in `GET /api/state` (the
    dedicated `GET /api/claude-bridge` says only whether one is set)."""
    out = dict(cfg)
    section = dict(cfg.get("claude_bridge") or {})
    section.pop("token", None)
    out["claude_bridge"] = section
    return out


def _without_feed_urls(aod_cfg: Dict[str, Any]) -> Dict[str, Any]:
    """The preview goes to the TV process through a window property that other add-ons can read: no feed URL in it."""
    for feed in (aod_cfg.get("calendar") or {}).get("feeds", []):
        feed.pop("url", None)
    return aod_cfg


def _claude_view(section: Dict[str, Any], status: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """The `claude_bridge` section as the browser may see it: no token, only whether one is set."""
    return {"enabled": section["enabled"], "url": section["url"], "has_token": bool(section["token"]),
            "poll_seconds": section["poll_seconds"], "stale_after_seconds": section["stale_after_seconds"], "status": status}


def _merge_claude(current: Dict[str, Any], data: Dict[str, Any]) -> Dict[str, Any]:
    """The new `claude_bridge` section for a PUT body: only the fields sent change. Raises 422 `invalid` (the message names the
    field and never contains the url or the token)."""
    _only(data, CLAUDE_FIELDS)
    merged = dict(current)
    for key in ("enabled", "url", "poll_seconds", "stale_after_seconds"):
        if key in data:
            merged[key] = data[key]
    clear = data.get("clear_token", False)
    if not isinstance(clear, bool):
        raise _invalid("clear_token: must be true or false")
    if clear and "token" in data:
        raise _invalid("token: cannot be sent together with clear_token")
    if "token" in data:
        token = data["token"]
        if not isinstance(token, str) or not token.strip():
            raise _invalid("token: send a new token, omit it to keep the saved one, or use clear_token to remove it")
        merged["token"] = token
    elif clear:
        merged["token"] = ""
    checked = config.validate_claude_bridge(merged)
    if ("url" in data and checked["url"] and checked["url"] != current["url"] and current["token"] and "token" not in data
            and not clear):
        raise _invalid("token: send the token again when the url changes (the saved token is never sent to a new address)")
    if checked["enabled"] and not (checked["url"] and checked["token"]):
        raise _invalid("enabled: set the url and the token first")
    return checked


def _claude_test_target(current: Dict[str, Any], data: Dict[str, Any]) -> Tuple[str, str]:
    """The (url, token) a bridge check uses: the given ones, else the saved ones. The saved token is never sent to a url
    that was not saved with it (422)."""
    _only(data, CLAUDE_TEST_FIELDS)
    url, token = current["url"], current["token"]
    if "url" in data:
        try:
            url = config.normalize_bridge_url(data["url"])
        except ValueError as exc:
            raise _invalid("url: %s" % exc) from None
    if "token" in data:
        try:
            token = config.normalize_bridge_token(data["token"])
        except ValueError as exc:
            raise _invalid("token: %s" % exc) from None
    if "url" in data and url != current["url"] and "token" not in data and current["token"]:
        raise _invalid("token: send the token too when you check a url that is not the saved one")
    return url, token


def _alarm_input(data: Dict[str, Any]) -> Dict[str, Any]:
    _only(data, ALARM_FIELDS)
    for key, allowed in ALARM_NESTED.items():
        if isinstance(data.get(key), dict):
            _only(data[key], allowed, key + ".")
    return data


def _find(cfg: Dict[str, Any], alarm_id: str) -> Optional[Dict[str, Any]]:
    for alarm in cfg["alarms"]:
        if alarm["id"] == alarm_id:
            return alarm
    return None


def _not_found() -> HttpError:
    return HttpError(404, "not_found", "No such alarm")


def _builtin_url(media_id: str) -> Optional[str]:
    """`builtin:<name>` -> `/builtin/<name>.png`, with the on-device resolver's safe-name rule; else None."""
    if modes_custom.resolve_builtin("/", media_id) is None:
        return None
    return "/builtin/%s.png" % media_id[len(_BUILTIN_PREFIX):]


def _browser_media(media_id: str) -> Optional[str]:
    if not isinstance(media_id, str):
        return None
    if media_id.startswith(_BUILTIN_PREFIX):
        return _builtin_url(media_id)
    return "/api/media/" + media_id if _MEDIA_ID.fullmatch(media_id) else None


# --- routes ---------------------------------------------------------------------------------------------

def register_routes(router: Router, deps: ApiDeps) -> None:
    store, engine, aod, reader = deps.store, deps.engine, deps.aod, deps.reader
    test_lock = threading.Lock()
    test_last: Dict[str, float] = {}
    player_read_failing = [False]

    def route(method: str, pattern: str, handler: Callable[[Request], Response], max_body: Optional[int] = None) -> None:
        if max_body is None and pattern.startswith("/api/aod"):
            max_body = AOD_MAX_BODY
        extra = {} if max_body is None else {"max_body": max_body}
        router.add(method, pattern, _mapped(handler), **extra)

    port_failing: Set[str] = set()

    def port_call(name: str, fn: Callable[..., Any], *args: Any) -> bool:
        """Call the AOD port; a failure is logged once per call name until it recovers, never raised."""
        try:
            fn(*args)
        except Exception as exc:  # noqa: BLE001
            if name not in port_failing:
                port_failing.add(name)
                log.error("api: AOD port %s failed: %r", name, exc)
            return False
        port_failing.discard(name)
        return True

    # state ----------------------------------------------------------------------------------------------

    def is_playing() -> Optional[bool]:
        try:
            value = bool(reader.is_playing())
        except Exception as exc:  # noqa: BLE001  (a player read must never take the state route down)
            if not player_read_failing[0]:
                player_read_failing[0] = True
                log.warning("api: reading the player state failed: %r", exc)
            return None
        player_read_failing[0] = False
        return value

    def get_state(req: Request) -> Response:
        upcoming = engine.next_alarm()
        return Response(body={
            "config": _public_config(store.get()),
            "next_alarm": {"id": upcoming[0], "fire_at": upcoming[1].isoformat()} if upcoming else None,
            "ringing": engine.status(),
            "playing": is_playing(),
            "config_error": _without_directories(store.last_error, _known_directories(store)),
            "using_last_good": store.using_last_good,
        })

    # alarms ---------------------------------------------------------------------------------------------

    def list_alarms(req: Request) -> Response:
        return Response(body=store.get()["alarms"])

    def create_alarm(req: Request) -> Response:
        data = _alarm_input(_body(req))
        if "id" in data:
            raise _invalid("id: is generated by the server")
        alarm = config.new_alarm(**data)

        def add(cfg: Dict[str, Any]) -> None:
            if len(cfg["alarms"]) >= MAX_ALARMS:
                raise _invalid("alarms: at most %d alarms are allowed" % MAX_ALARMS)
            cfg["alarms"].append(alarm)

        saved = _find(store.update(add), alarm["id"])
        return Response(201, saved, {"Location": "/api/alarms/" + alarm["id"]})

    def replace_alarm(req: Request) -> Response:
        alarm_id = req.params["id"]
        data = _alarm_input(_body(req))
        if "time" not in data:
            raise _invalid("time: is required (PUT replaces the whole alarm)")
        if "days" not in data and "one_shot_date" not in data:
            raise _invalid("days: is required, or one_shot_date (PUT replaces the whole alarm)")
        if "id" in data and data["id"] != alarm_id:
            raise _invalid("id: must match the id in the URL")
        data["id"] = alarm_id
        alarm = config.new_alarm(**data)

        def replace(cfg: Dict[str, Any]) -> None:
            for index, existing in enumerate(cfg["alarms"]):
                if existing["id"] == alarm_id:
                    cfg["alarms"][index] = alarm
                    return
            raise _not_found()

        return Response(body=_find(store.update(replace), alarm_id))

    def delete_alarm(req: Request) -> Response:
        alarm_id = req.params["id"]

        def remove(cfg: Dict[str, Any]) -> None:
            kept = [a for a in cfg["alarms"] if a["id"] != alarm_id]
            if len(kept) == len(cfg["alarms"]):
                raise _not_found()
            cfg["alarms"] = kept

        store.update(remove)  # a ringing or snoozed alarm is cancelled by the engine itself on its next tick
        return Response(204)

    def test_alarm(req: Request) -> Response:
        alarm_id = req.params["id"]
        if _find(store.get(), alarm_id) is None:
            raise _not_found()
        with test_lock:
            now = deps.clock()
            for key in [k for k, t in test_last.items() if now - t >= TEST_INTERVAL]:
                del test_last[key]
            last = test_last.get(alarm_id)
            if last is not None:
                wait = max(1, int(TEST_INTERVAL - (now - last) + 0.999))
                raise HttpError(429, "rate_limited", "A test alarm was just started; wait a few seconds",
                                {"Retry-After": str(wait)})
            test_last[alarm_id] = now
        if not engine.fire_test(alarm_id):
            with test_lock:
                test_last.pop(alarm_id, None)  # nothing started: do not use up the budget
            if engine.status()["state"] != "idle":
                raise HttpError(409, "already_ringing", "An alarm is already active")
            raise _not_found()
        return Response(202, {"ok": True})

    def snooze(req: Request) -> Response:
        if not engine.snooze():
            raise HttpError(409, "not_ringing", "No alarm is ringing")
        return _ok()

    def dismiss(req: Request) -> Response:
        # ends a ringing alarm and cancels a snoozed one; 409 only when nothing is active
        if not engine.dismiss():
            raise HttpError(409, "not_ringing", "No alarm is ringing or snoozed")
        return _ok()

    # aod ------------------------------------------------------------------------------------------------

    def get_aod(req: Request) -> Response:
        return Response(body=store.get()["aod"])

    def put_aod(req: Request) -> Response:
        data = _body(req)
        saved = store.update(lambda cfg: cfg.__setitem__("aod", _keep_calendar_extras(data, cfg["aod"])))
        # the config is saved: a failing port must not turn that into an error answer
        port_call("preview(None)", aod.preview, None)  # a saved config replaces any draft on the TV
        port_call("config_changed", aod.config_changed)
        if deps.calendar is not None:
            port_call("calendar.config_changed", deps.calendar.config_changed)   # feeds added, removed or changed
        return Response(body=saved["aod"])

    def open_aod(req: Request) -> Response:
        if not port_call("open", aod.open):
            raise HttpError(502, "port_failed", "The display could not be opened")
        return _ok()

    def close_aod(req: Request) -> Response:
        if not port_call("close", aod.close):
            raise HttpError(502, "port_failed", "The display could not be closed")
        return _ok()

    def preview_aod(req: Request) -> Response:
        data = _body(req)
        _only(data, ("aod",))
        if "aod" not in data:
            raise _invalid("aod: is required (an object, or null to clear the preview)")
        draft = data["aod"]
        if draft is None:
            shown = port_call("preview(None)", aod.preview, None)
        elif isinstance(draft, dict):
            shown = port_call("preview", aod.preview, _without_feed_urls(_normalized_aod(draft)))
        else:
            raise _invalid("aod: must be an object or null")
        if not shown:
            raise HttpError(502, "port_failed", "The display could not show the preview")
        return _ok()

    def expand(req: Request) -> Response:
        data = _body(req)
        _only(data, ("template", "params"))
        try:
            return Response(body={"layers": templates.expand(data.get("template"), data.get("params", {}))})
        except ValueError as exc:
            raise _invalid(exc) from None

    def describe(req: Request) -> Response:
        return Response(body=templates.describe())

    def controls(req: Request) -> Response:
        data = _body(req)
        _only(data, ("aod", "now"))
        if "aod" not in data:
            raise _invalid("aod: is required")
        cfg = _normalized_aod(data["aod"])
        raw_now = data.get("now")
        bad_now = "now: must be an ISO 8601 date and time within a sane range, e.g. 2026-11-16T06:30:05"
        if raw_now is None:
            now = deps.now()
        else:
            try:
                if not isinstance(raw_now, str):
                    raise ValueError("not a string")
                text = raw_now.strip()
                if text[-1:] in ("Z", "z"):
                    text = text[:-1] + "+00:00"  # Python 3.8-3.10 reject a trailing Z
                now = datetime.fromisoformat(text)
                if now.tzinfo is not None:
                    now = now.astimezone().replace(tzinfo=None)  # offset-aware input becomes naive local time
            except (ValueError, OverflowError, OSError):
                raise _invalid(bad_now) from None
        mode = cfg["mode"]
        try:
            if mode == "digital":
                layers = templates.digital_layers(cfg["digital"], cfg["common"]["show_next_alarm"])
            elif mode == "custom":
                layers = templates.effective_layers(cfg["custom"])
            else:
                raise HttpError(400, "unsupported_mode", "Mode %s is drawn by the browser itself" % mode)
        except ValueError as exc:
            raise _invalid("aod.custom: %s" % exc) from None
        status = engine.status()
        snooze_until = None
        if status["state"] == "snoozed" and status.get("next_fire"):
            snooze_until = datetime.fromisoformat(str(status["next_fire"]))
        try:
            upcoming = scheduler.next_alarm(store.get()["alarms"], now)
            specs = modes_custom.plan_controls(layers, _browser_media, now, modes_custom.RenderContext(
                formats.ENGLISH, upcoming, snooze_until))
        except (OverflowError, OSError):  # a date at the edge of the supported range
            raise _invalid(bad_now) from None
        return Response(body={"layers": layers, "controls": [asdict(spec) for spec in specs]})

    # playback options -----------------------------------------------------------------------------------

    def get_playback(req: Request) -> Response:
        return Response(body=store.get()["playback"])

    def put_playback(req: Request) -> Response:
        data = _body(req)
        _only(data, config.DEFAULT_CONFIG["playback"])
        return Response(body=store.update(lambda cfg: cfg.__setitem__("playback", data))["playback"])

    # music options (add-on settings) --------------------------------------------------------------------

    def music_settings() -> MusicSettingsPort:
        if deps.settings is None:
            raise HttpError(503, "unavailable", "The add-on settings are not available")
        return deps.settings

    def read_music(settings: MusicSettingsPort) -> Dict[str, bool]:
        return {key: bool(settings.get_bool(key, MUSIC_DEFAULTS[key])) for key in MUSIC_KEYS}

    music_lock = threading.Lock()   # one music read/write/rollback at a time: two PUTs never interleave key by key

    def get_music(req: Request) -> Response:
        settings = music_settings()
        with music_lock:
            return Response(body=read_music(settings))

    def put_music(req: Request) -> Response:
        settings = music_settings()
        data = _body(req)
        _only(data, MUSIC_KEYS)
        for key in MUSIC_KEYS:
            if key not in data:
                raise _invalid("%s: is required (PUT replaces all three music options)" % key)
            if type(data[key]) is not bool:
                raise _invalid("%s: must be true or false" % key)
        with music_lock:
            before = read_music(settings)
            written = []
            try:
                for key in MUSIC_KEYS:
                    if data[key] != before[key]:
                        settings.set_bool(key, data[key])
                        written.append(key)
            except Exception:
                for key in written:                      # best effort: do not leave half of a PUT applied
                    try:
                        settings.set_bool(key, before[key])
                    except Exception as exc:  # noqa: BLE001
                        log.error("api: cannot restore the setting %s: %r", key, exc)
                raise                                    # the server answers a generic 500 and logs the cause
            return Response(body=read_music(settings))

    # calendar feeds ------------------------------------------------------------------------------------------

    def calendar_port() -> CalendarPort:
        if deps.calendar is None:
            raise HttpError(503, "unavailable", "The calendar feeds are not available")
        return deps.calendar

    def calendar_status(req: Request) -> Response:
        return Response(body={"feeds": calendar_port().status()})

    def calendar_refresh_all(req: Request) -> Response:
        queued = calendar_port().refresh()
        return Response(202, {"ok": True, "queued": len(queued)})

    def calendar_refresh_one(req: Request) -> Response:
        port = calendar_port()
        feed_id = req.params["id"]
        feed = next((f for f in store.get()["aod"]["calendar"]["feeds"] if f["id"] == feed_id), None)
        if feed is None:
            raise HttpError(404, "not_found", "No such calendar feed")
        if not feed["enabled"]:
            raise HttpError(409, "feed_disabled", "The feed is disabled")
        queued = port.refresh(feed_id)
        return Response(202, {"ok": True, "queued": len(queued)})

    # claude bridge ---------------------------------------------------------------------------------------------

    claude_lock = threading.Lock()                 # one bridge check at a time
    claude_ended: Dict[str, Optional[float]] = {"at": None}

    def claude_status() -> Optional[Dict[str, Any]]:
        if deps.claude is None:
            return None
        try:
            return deps.claude.status()
        except Exception as exc:  # noqa: BLE001  (the settings must stay readable when the poller misbehaves)
            log.error("api: the Claude status failed: %s", type(exc).__name__)
            return None

    def get_claude(req: Request) -> Response:
        return Response(body=_claude_view(store.get()["claude_bridge"], claude_status()))

    def put_claude(req: Request) -> Response:
        data = _body(req)
        saved = store.update(lambda cfg: cfg.__setitem__("claude_bridge", _merge_claude(cfg["claude_bridge"], data)))
        if deps.claude is not None:
            port_call("claude.config_changed", deps.claude.config_changed)
        return Response(body=_claude_view(saved["claude_bridge"], claude_status()))

    def test_claude(req: Request) -> Response:
        port = deps.claude
        if port is None:
            raise HttpError(503, "unavailable", "The Claude status is not available")
        data = {} if req.content_length == 0 else _body(req)
        url, token = _claude_test_target(store.get()["claude_bridge"], data)
        if not url or not token:                   # nothing to ask: say so without a request
            return Response(body={"ok": False, "reason": bridge_model.INVALID_CONFIG,
                                  "message": bridge_model.explain(bridge_model.INVALID_CONFIG), "http_status": None,
                                  "source": None, "source_code": None, "counts": None, "elapsed_ms": 0})
        if not claude_lock.acquire(blocking=False):
            raise HttpError(409, "busy", "A bridge check is already running")
        try:
            last = claude_ended["at"]
            if last is not None:
                elapsed = deps.clock() - last
                if 0 <= elapsed < CLAUDE_TEST_GAP:
                    raise HttpError(429, "rate_limited", "A bridge check just ended; wait a moment",
                                    {"Retry-After": str(max(1, int(CLAUDE_TEST_GAP - elapsed + 0.999)))})
            try:
                result = port.test(url, token)
            finally:
                claude_ended["at"] = deps.clock()
        finally:
            claude_lock.release()
        return Response(body=result)

    route("GET", "/api/state", get_state)
    route("GET", "/api/alarms", list_alarms)
    route("POST", "/api/alarms", create_alarm)
    route("PUT", "/api/alarms/{id}", replace_alarm)
    route("DELETE", "/api/alarms/{id}", delete_alarm)
    route("POST", "/api/alarms/{id}/test", test_alarm)
    route("POST", "/api/alarm/snooze", snooze)
    route("POST", "/api/alarm/dismiss", dismiss)
    route("GET", "/api/aod", get_aod)
    route("PUT", "/api/aod", put_aod)
    route("POST", "/api/aod/open", open_aod)
    route("POST", "/api/aod/close", close_aod)
    route("POST", "/api/aod/preview", preview_aod)
    route("POST", "/api/aod/expand", expand)
    route("POST", "/api/aod/controls", controls)
    route("GET", "/api/aod/templates", describe)
    route("GET", "/api/playback", get_playback)
    route("PUT", "/api/playback", put_playback)
    route("GET", "/api/music", get_music)
    route("PUT", "/api/music", put_music)
    route("GET", "/api/claude-bridge", get_claude)
    route("PUT", "/api/claude-bridge", put_claude)
    route("POST", "/api/claude-bridge/test", test_claude)
    route("GET", "/api/calendar/status", calendar_status)
    route("POST", "/api/calendar/refresh", calendar_refresh_all)
    route("POST", "/api/calendar/feeds/{id}/refresh", calendar_refresh_one)

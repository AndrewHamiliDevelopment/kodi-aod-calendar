"""IPC between the service, the AOD window and the web server.

The AOD window and the service are separate Kodi script instances, so they share state only through
Window(10000) properties and talk through NotifyAll notifications. xbmc and xbmcgui are resolved at
call time (not import time) so tests can monkeypatch them.
"""
from __future__ import annotations

import json
import math
import time
from datetime import datetime
from typing import Callable, NamedTuple, Optional, Tuple

import xbmc
import xbmcgui

from resources.lib import claude_summary

ADDON_ID = "service.alarmclock"
COMMANDS = ("snooze", "dismiss", "close_aod")
MAX_NOTIFICATION_BYTES = 4096  # real payloads are tiny; anything bigger is dropped unparsed
MAX_PREVIEW_BYTES = 65536      # an aod config section in a preview; bigger is refused on write, ignored on read
PREVIEW_ENVELOPE_BYTES = 128   # room for the {"aod": ..., "expires_at": ...} wrapper around that section
MAX_POLLED_BYTES = 256         # the calendar freshness summary is two small fields; anything bigger is ignored
PREVIEW_TTL_SECONDS = 120.0    # a preview lapses this long after its last publish; the web client refreshes it

PROP_RINGING = "alarmclock.ringing"
PROP_PREVIEW = "alarmclock.preview"
PROP_SNOOZE_UNTIL = "alarmclock.snooze_until"
PROP_CALENDAR_POLLED = "alarmclock.calendar_polled"   # {"last_ok": naive local ISO | null, "failing": int}
PROP_CLAUDE_STATUS = "alarmclock.claude_status"   # claude_summary.to_json(): counts, short aliases, a code; never a secret
MAX_CLAUDE_BYTES = claude_summary.MAX_BYTES        # 512; a bigger value is ignored unparsed
PROP_AOD_OPEN = "alarmclock.aod_open"
PROP_AOD_BEAT = "alarmclock.aod_beat"    # epoch seconds of the last sign of life of the open AOD window
AOD_BEAT_FRESH_SECONDS = 6.0             # the window beats every ~1 s (its tick); this tolerates a stalled tick

_HOME_WINDOW = 10000


# --- notifications -------------------------------------------------------------------

def send_command(cmd: str) -> None:
    if cmd not in COMMANDS:
        raise ValueError("unknown command: %r" % (cmd,))
    xbmc.executebuiltin("NotifyAll(%s,command,%s)" % (ADDON_ID, json.dumps({"cmd": cmd})))


def notify_config_changed() -> None:
    xbmc.executebuiltin("NotifyAll(%s,config_changed)" % ADDON_ID)


def open_aod(auto: bool = False) -> None:
    """Launch the AOD window script; `auto` tells it the service opened it by itself (it may yield)."""
    xbmc.executebuiltin("RunScript(%s,aod,auto)" % ADDON_ID if auto else "RunScript(%s,aod)" % ADDON_ID)


def _loads_capped(data):
    """json.loads for notification data; None when it is oversize, not text, or not valid JSON."""
    if not isinstance(data, (str, bytes, bytearray)) or len(data) > MAX_NOTIFICATION_BYTES:
        return None
    try:
        return json.loads(data)
    except (TypeError, ValueError, RecursionError):
        return None


def _extract_object(data) -> Optional[dict]:
    """Pull the JSON object out of Kodi's notification data.

    Accepts a bare object string, a list whose first element is an object, or a list whose first
    element is a string holding a JSON object (how a script-sent builtin NotifyAll arrives).
    """
    value = _loads_capped(data)
    if isinstance(value, list):
        if not value:
            return None
        value = value[0]
        if isinstance(value, str):
            value = _loads_capped(value)
    return value if isinstance(value, dict) else None


def parse_notification(sender: str, method: str, data: str) -> Optional[Tuple[str, dict]]:
    if sender != ADDON_ID:
        return None
    if method == "Other.config_changed":
        return ("config_changed", {})
    if method != "Other.command":
        return None
    payload = _extract_object(data)
    if payload is None:
        return None
    cmd = payload.get("cmd")
    if not isinstance(cmd, str) or cmd not in COMMANDS:
        return None
    return ("command", {"cmd": cmd})


# --- window properties ---------------------------------------------------------------

def _window():
    return xbmcgui.Window(_HOME_WINDOW)


def _publish_json(name: str, value: Optional[dict]) -> None:
    if value is None:
        _window().clearProperty(name)
        return
    _window().setProperty(name, json.dumps(value))


def _read_json(name: str, max_bytes: Optional[int] = None) -> Optional[dict]:
    raw = _window().getProperty(name)
    if not raw or (max_bytes is not None and len(raw) > max_bytes):
        return None
    try:
        value = json.loads(raw)
    except (ValueError, RecursionError):
        return None
    return value if isinstance(value, dict) else None


def publish_ringing(info: Optional[dict]) -> None:
    _publish_json(PROP_RINGING, info)


def read_ringing() -> Optional[dict]:
    return _read_json(PROP_RINGING)


def publish_preview(aod_cfg: Optional[dict], now: Callable[[], float] = time.time) -> None:
    """Publish an aod config override that lapses PREVIEW_TTL_SECONDS from now (None clears it at once).

    Stored as {"aod": {...}, "expires_at": <epoch seconds>}; publishing again restarts the clock.
    Raises ValueError when the aod section is oversize.
    """
    if aod_cfg is None:
        _window().clearProperty(PROP_PREVIEW)
        return
    if len(json.dumps(aod_cfg)) > MAX_PREVIEW_BYTES:
        raise ValueError("%s is too large (over %d bytes)" % (PROP_PREVIEW, MAX_PREVIEW_BYTES))
    _window().setProperty(PROP_PREVIEW, json.dumps({"aod": aod_cfg, "expires_at": now() + PREVIEW_TTL_SECONDS}))


def read_preview(now: Callable[[], float] = time.time) -> Optional[dict]:
    """The aod override while it is unexpired; None when absent, expired, oversize, malformed or not an envelope.

    A payload without a valid `expires_at` (for example a plain dict left by an older version) is ignored, as is
    one that claims to expire further ahead than the TTL (a clock that jumped), so a stale preview cannot stick.
    """
    value = _read_json(PROP_PREVIEW, MAX_PREVIEW_BYTES + PREVIEW_ENVELOPE_BYTES)
    if value is None:
        return None
    aod, expires_at = value.get("aod"), value.get("expires_at")
    if not isinstance(aod, dict) or isinstance(expires_at, bool) or not isinstance(expires_at, (int, float)):
        return None
    if not math.isfinite(expires_at):
        return None
    remaining = expires_at - now()
    if remaining <= 0 or remaining > PREVIEW_TTL_SECONDS:
        return None
    return aod


def publish_snooze(until: Optional[datetime]) -> None:
    if until is None:
        _window().clearProperty(PROP_SNOOZE_UNTIL)
    else:
        _window().setProperty(PROP_SNOOZE_UNTIL, until.isoformat())


def read_snooze() -> Optional[datetime]:
    raw = _window().getProperty(PROP_SNOOZE_UNTIL)
    if not raw:
        return None
    try:
        return datetime.fromisoformat(raw)
    except ValueError:
        return None


class CalendarPolled(NamedTuple):
    """What the calendar poller last published: the newest successful poll (naive local time, None before the first one)
    and how many enabled feeds failed their latest attempt."""
    last_ok: Optional[datetime]
    failing: int


def publish_calendar_polled(last_ok: Optional[str], failing: int) -> None:
    """Publish the poller's summary as compact JSON. `last_ok` is a naive local ISO string (or None). The cache file
    only rewrites its stamps hourly, so this property is how the TV sees a poll the moment it lands."""
    _window().setProperty(PROP_CALENDAR_POLLED,
                          json.dumps({"last_ok": last_ok, "failing": int(failing)}, separators=(",", ":")))


def clear_calendar_polled() -> None:
    _window().clearProperty(PROP_CALENDAR_POLLED)


def read_calendar_polled() -> Optional[CalendarPolled]:
    """The published summary; None when absent, oversize, malformed, missing a key, or with a field of the wrong type (a timestamp
    that is not a naive ISO time, a negative or non-integer count). Never raises."""
    try:
        value = _read_json(PROP_CALENDAR_POLLED, MAX_POLLED_BYTES)
        if value is None:
            return None
        if "last_ok" not in value or "failing" not in value:      # both keys are required (last_ok may be an explicit null)
            return None
        failing, raw = value["failing"], value["last_ok"]
        if isinstance(failing, bool) or not isinstance(failing, int) or failing < 0:
            return None
        if raw is None:
            return CalendarPolled(None, failing)
        if not isinstance(raw, str):
            return None
        last_ok = datetime.fromisoformat(raw)
        return CalendarPolled(last_ok, failing) if last_ok.tzinfo is None else None
    except (ValueError, TypeError, OverflowError):
        return None


def publish_claude_status(summary: Optional[claude_summary.Summary]) -> None:
    """Publish what the TV shows about the Claude agents (`claude_summary.to_json`, at most MAX_CLAUDE_BYTES bytes); None
    clears it. Window properties are readable by other add-ons, so the summary holds counts, cleaned aliases and fixed
    codes only (see claude_summary). Callers publish only when it changed."""
    if summary is None:
        clear_claude_status()
        return
    _window().setProperty(PROP_CLAUDE_STATUS, claude_summary.to_json(summary))


def clear_claude_status() -> None:
    _window().clearProperty(PROP_CLAUDE_STATUS)


def read_claude_status() -> Optional[claude_summary.Summary]:
    """The published summary; None when absent, oversize, or anything but exactly what `publish_claude_status` writes. Never
    raises."""
    try:
        return claude_summary.parse(_window().getProperty(PROP_CLAUDE_STATUS))
    except Exception:  # noqa: BLE001  (a property read must never take the window or the service down)
        return None


def publish_aod_open(is_open: bool, now: Callable[[], float] = time.time) -> None:
    """Set or clear the flag the openers look at. Opening also stamps the heartbeat, closing clears both."""
    if is_open:
        _window().setProperty(PROP_AOD_OPEN, "true")
        publish_aod_beat(now)
    else:
        _window().clearProperty(PROP_AOD_OPEN)
        _window().clearProperty(PROP_AOD_BEAT)


def publish_aod_beat(now: Callable[[], float] = time.time) -> None:
    """Stamp "this AOD window is alive right now" (called by the window's tick thread every second)."""
    _window().setProperty(PROP_AOD_BEAT, repr(float(now())))


def is_aod_open() -> bool:
    return _window().getProperty(PROP_AOD_OPEN) == "true"


def is_aod_window_alive(now: Callable[[], float] = time.time) -> bool:
    """An AOD window is up AND beating: the flag is set and its heartbeat is at most AOD_BEAT_FRESH_SECONDS old.

    Stricter than `is_aod_open` (a window of an older version sets the flag but never beats, and a killed script leaves
    a flag behind), so it is used only where a wrong "no" is harmless to keep: the service start decides whether the
    flag it finds is stale, and a new window refuses to stack on a live one. Never raises."""
    try:
        if not is_aod_open():
            return False
        age = now() - float(_window().getProperty(PROP_AOD_BEAT))
        return math.isfinite(age) and 0 <= age <= AOD_BEAT_FRESH_SECONDS
    except (ValueError, TypeError, OverflowError):
        return False

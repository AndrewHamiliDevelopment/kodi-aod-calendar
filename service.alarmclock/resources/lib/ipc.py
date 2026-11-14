"""IPC between the service, the AOD window and the web server.

The AOD window and the service are separate Kodi script instances, so they share state only through
Window(10000) properties and talk through NotifyAll notifications. xbmc and xbmcgui are resolved at
call time (not import time) so tests can monkeypatch them.
"""
from __future__ import annotations

import json
from datetime import datetime
from typing import Optional, Tuple

import xbmc
import xbmcgui

ADDON_ID = "service.alarmclock"
COMMANDS = ("snooze", "dismiss", "close_aod")
MAX_NOTIFICATION_BYTES = 4096  # real payloads are tiny; anything bigger is dropped unparsed
MAX_PREVIEW_BYTES = 65536      # a preview is an aod config section; bigger is refused on write, ignored on read

PROP_RINGING = "alarmclock.ringing"
PROP_PREVIEW = "alarmclock.preview"
PROP_SNOOZE_UNTIL = "alarmclock.snooze_until"
PROP_AOD_OPEN = "alarmclock.aod_open"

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


def _publish_json(name: str, value: Optional[dict], max_bytes: Optional[int] = None) -> None:
    if value is None:
        _window().clearProperty(name)
        return
    text = json.dumps(value)
    if max_bytes is not None and len(text) > max_bytes:
        raise ValueError("%s is too large (%d > %d bytes)" % (name, len(text), max_bytes))
    _window().setProperty(name, text)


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


def publish_preview(aod_cfg: Optional[dict]) -> None:
    """Publish an aod config override (None clears it); raises ValueError when it is oversize."""
    _publish_json(PROP_PREVIEW, aod_cfg, MAX_PREVIEW_BYTES)


def read_preview() -> Optional[dict]:
    """The preview override, or None when absent, oversize, not JSON or not an object."""
    return _read_json(PROP_PREVIEW, MAX_PREVIEW_BYTES)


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


def publish_aod_open(is_open: bool) -> None:
    if is_open:
        _window().setProperty(PROP_AOD_OPEN, "true")
    else:
        _window().clearProperty(PROP_AOD_OPEN)


def is_aod_open() -> bool:
    return _window().getProperty(PROP_AOD_OPEN) == "true"

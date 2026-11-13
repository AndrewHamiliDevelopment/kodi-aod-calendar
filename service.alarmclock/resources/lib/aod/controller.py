"""Pure per-second decisions of the AOD window (no Kodi objects).

The window feeds in three read-only ports (player, ringing property, config) and applies the
TickResult. The only player access is the injected `is_playing` (rules 4/5, spec section 2).
"""
from __future__ import annotations

import copy
import os
from dataclasses import dataclass
from datetime import datetime
from typing import Callable, Dict, Optional, Tuple

from resources.lib import config, log
from resources.lib.aod import formats, policy

SCREENSAVER_RESET_SECONDS = 20.0


@dataclass(frozen=True)
class TickResult:
    close: bool
    offset: Optional[Tuple[int, int]]
    reset_screensaver: bool
    ringing: bool
    placeholder_text: str


def _section(cfg, *keys):
    """Walk nested dicts; whatever is not a dict along the way yields an empty dict."""
    node = cfg
    for key in keys:
        node = node.get(key) if isinstance(node, dict) else None
    return node if isinstance(node, dict) else {}


def _default_common() -> dict:
    return config.DEFAULT_CONFIG["aod"]["common"]


class AodController:
    def __init__(self, *, auto_opened: bool, is_playing: Callable[[], bool],
                 read_ringing: Callable[[], Optional[dict]], read_config: Callable[[], dict],
                 now: Callable[[], datetime]):
        self._auto_opened = auto_opened
        self._is_playing = is_playing
        self._read_ringing = read_ringing
        self._read_config = read_config
        self._now = now
        self._cfg = self._fresh_config(None)
        self._last_minute: Optional[int] = None
        self._shifted = False  # the window is currently away from the origin
        self._offset: Tuple[int, int] = (0, 0)  # the last offset handed out
        self._last_reset: Optional[datetime] = None

    def _fresh_config(self, previous: Optional[dict]) -> dict:
        try:
            cfg = self._read_config()
            if isinstance(cfg, dict):
                return cfg
        except Exception as exc:
            log.warning("AOD config read failed: %r", exc)
        return previous if previous is not None else copy.deepcopy(config.DEFAULT_CONFIG)

    def current_offset(self) -> Tuple[int, int]:
        """The shift the window should be at now: the last offset returned by tick(), or (0, 0)."""
        return self._offset

    def reload(self) -> None:
        self._cfg = self._fresh_config(self._cfg)

    def _common(self, key: str):
        value = _section(self._cfg, "aod", "common").get(key)
        return _default_common()[key] if value is None else value

    def _analog(self) -> dict:
        """The analog section over its defaults; a missing or null key falls back to the default."""
        out = copy.deepcopy(config.DEFAULT_CONFIG["aod"]["analog"])
        for key, value in _section(self._cfg, "aod", "analog").items():
            if key in out and value is not None:
                out[key] = value
        return out

    def _calendar(self) -> dict:
        """The calendar section over its defaults; a missing or null key falls back to the default."""
        out = copy.deepcopy(config.DEFAULT_CONFIG["aod"]["calendar"])
        for key, value in _section(self._cfg, "aod", "calendar").items():
            if key in out and value is not None:
                out[key] = value
        return out

    def _alarms(self) -> list:
        alarms = self._cfg.get("alarms") if isinstance(self._cfg, dict) else None
        return copy.deepcopy(alarms) if isinstance(alarms, list) else []

    def view(self) -> Dict[str, object]:
        background = self._common("background")
        if not isinstance(background, dict):
            background = _default_common()["background"]
        try:
            dim = float(self._common("dim_level"))
        except (TypeError, ValueError):
            dim = float(_default_common()["dim_level"])
        return {"background": {"type": background.get("type", "solid"),
                               "value": background.get("value", "#000000")},
                "dim_level": dim,
                "mode": _section(self._cfg, "aod").get("mode") or config.DEFAULT_CONFIG["aod"]["mode"],
                "analog": self._analog(), "calendar": self._calendar(), "alarms": self._alarms()}

    def _yield_to_playback(self) -> bool:
        value = _section(self._cfg, "playback").get("yield_aod_to_playback")
        return config.DEFAULT_CONFIG["playback"]["yield_aod_to_playback"] if value is None else bool(value)

    def tick(self) -> TickResult:
        playing = bool(self._is_playing())
        ringing = self._read_ringing() is not None
        now = self._now()

        close = policy.should_close_on_playback(self._auto_opened, self._yield_to_playback(), playing,
                                                ringing)
        reset = False
        if policy.wants_inhibit(True, playing, ringing):
            elapsed = None if self._last_reset is None else (now - self._last_reset).total_seconds()
            if elapsed is None or elapsed < 0 or elapsed >= SCREENSAVER_RESET_SECONDS:
                reset = True
                self._last_reset = now

        offset: Optional[Tuple[int, int]] = None
        if self._common("burn_in_shift"):
            minute = now.hour * 60 + now.minute
            if minute != self._last_minute:
                self._last_minute = minute
                self._shifted = True
                offset = policy.burn_in_offset(minute)
                self._offset = offset
        else:
            self._last_minute = None
            if self._shifted:
                self._shifted = False
                offset = (0, 0)
                self._offset = offset

        text = "AOD " + formats.format_time(now, "24h", True)[0]
        return TickResult(close=close, offset=offset, reset_screensaver=reset, ringing=ringing,
                          placeholder_text=text)


def view_textures(view: dict, media_dir: str,
                  resolve_media: Optional[Callable[[str], Optional[str]]] = None) -> Dict[str, str]:
    """Image paths and ARGB colors for the background and dim controls (what the window applies)."""
    white = os.path.join(media_dir, "white.png")
    black = os.path.join(media_dir, "black.png")
    background = view["background"]
    image, color = white, "FF000000"
    if background["type"] == "solid":
        value = str(background["value"])
        image, color = white, "FF" + value[1:]
    elif background["type"] == "image" and resolve_media is not None:
        path = resolve_media(str(background["value"]))
        if path:
            image, color = path, "FFFFFFFF"
    dim = min(1.0, max(0.0, float(view["dim_level"])))
    return {"background_image": image, "background_color": color, "dim_image": black,
            "dim_color": "%02X000000" % round(dim * 255)}

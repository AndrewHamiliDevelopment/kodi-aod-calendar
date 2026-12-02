"""Pure per-second decisions of the AOD window (no Kodi objects).

The window feeds in three read-only ports (player, ringing property, config) and applies the
TickResult. The only player access is the injected `is_playing` (rules 4/5, spec section 2), or, while the
opt-in `aod_during_music` setting is on, `playing_kind` instead of it (still one read per tick): then an
auto-opened window stays while AUDIO plays and still yields to video. With the setting off nothing differs.
"""
from __future__ import annotations

import copy
import os
from dataclasses import dataclass
from datetime import datetime
from typing import Callable, Dict, Optional, Tuple

from resources.lib import config, log
from resources.lib.aod import policy
from resources.lib.aod.music_settings import MusicSettings

SCREENSAVER_RESET_SECONDS = 20.0
MODES = ("digital", "analog", "calendar", "custom")


@dataclass(frozen=True)
class TickResult:
    close: bool
    offset: Optional[Tuple[int, int]]
    reset_screensaver: bool
    ringing: bool
    music: MusicSettings = MusicSettings()     # the music options read this tick (defaults when unavailable)
    playing_kind: Optional[str] = None         # "audio" / "video" / None; only read while aod_during_music is on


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
                 now: Callable[[], datetime],
                 read_preview: Optional[Callable[[], Optional[dict]]] = None,
                 playing_kind: Optional[Callable[[], Optional[str]]] = None,
                 read_music: Optional[Callable[[], MusicSettings]] = None, screensaver: bool = False):
        self._screensaver = screensaver         # the window is Kodi's screensaver: it never inhibits (policy)
        self._playing_kind = playing_kind
        self._read_music = read_music
        self._auto_opened = auto_opened
        self._is_playing = is_playing
        self._read_ringing = read_ringing
        self._read_config = read_config
        self._now = now
        self._read_preview = read_preview
        self._preview_applied = False           # the last view was built with a non-empty preview laid over it
        self._base = self._fresh_config(None)   # the saved config; the preview is laid over it
        self._cfg = self._with_preview(self._base)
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

    def _with_preview(self, base: dict) -> dict:
        """The saved config with the preview override laid over its aod section (never mutates `base`)."""
        self._preview_applied = False
        if self._read_preview is None:
            return base
        try:
            preview = self._read_preview()
        except Exception as exc:
            log.warning("AOD preview read failed: %r", exc)
            return base
        if not isinstance(preview, dict) or not preview:
            return base
        self._preview_applied = True
        aod = dict(base.get("aod")) if isinstance(base.get("aod"), dict) else {}
        for key, value in preview.items():
            if isinstance(value, dict) and isinstance(aod.get(key), dict):
                merged = dict(aod[key])
                merged.update(value)
                aod[key] = merged
            else:
                aod[key] = value
        out = dict(base)
        out["aod"] = copy.deepcopy(aod)
        return out

    def current_offset(self) -> Tuple[int, int]:
        """The shift the window should be at now: the last offset returned by tick(), or (0, 0)."""
        return self._offset

    def preview_active(self) -> bool:
        """True while the view being drawn has a web preview laid over the saved config (as of the last load or reload)."""
        return self._preview_applied

    def preview_expired(self) -> bool:
        """True when a preview is on screen but the published one is gone (expired or cleared): reload to drop it.

        Reads the preview only while one is applied, so an idle window costs nothing. A failing reader is not
        expiry (the preview stays until a reload says otherwise).
        """
        if not self._preview_applied or self._read_preview is None:
            return False
        try:
            preview = self._read_preview()
        except Exception as exc:
            log.warning("AOD preview read failed: %r", exc)
            return False
        return not isinstance(preview, dict) or not preview

    def reload(self) -> None:
        self._base = self._fresh_config(self._base)
        self._cfg = self._with_preview(self._base)

    def _common(self, key: str):
        value = _section(self._cfg, "aod", "common").get(key)
        return _default_common()[key] if value is None else value

    def _merged(self, name: str) -> dict:
        """An aod section over its defaults (deep copies, never the cached config); null/missing falls back."""
        out = copy.deepcopy(config.DEFAULT_CONFIG["aod"][name])
        for key, value in _section(self._cfg, "aod", name).items():
            if key in out and value is not None:
                out[key] = copy.deepcopy(value)
        return out

    def _analog(self) -> dict:
        return self._merged("analog")

    def _calendar(self) -> dict:
        return self._merged("calendar")

    def _alarms(self) -> list:
        alarms = self._cfg.get("alarms") if isinstance(self._cfg, dict) else None
        return copy.deepcopy(alarms) if isinstance(alarms, list) else []

    def _mode(self) -> str:
        mode = _section(self._cfg, "aod").get("mode")
        return mode if isinstance(mode, str) and mode in MODES else config.DEFAULT_CONFIG["aod"]["mode"]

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
                "mode": self._mode(),
                "analog": self._analog(), "calendar": self._calendar(), "alarms": self._alarms(),
                "digital": self._merged("digital"), "custom": self._merged("custom"),
                "show_next_alarm": bool(self._common("show_next_alarm"))}

    def _yield_to_playback(self) -> bool:
        value = _section(self._cfg, "playback").get("yield_aod_to_playback")
        return config.DEFAULT_CONFIG["playback"]["yield_aod_to_playback"] if value is None else bool(value)

    def _music(self) -> MusicSettings:
        """The music options (fresh each tick, the reader caches); the defaults when missing or failing."""
        if self._read_music is None or self._playing_kind is None:
            return MusicSettings()
        try:
            value = self._read_music()
            return value if isinstance(value, MusicSettings) else MusicSettings()
        except Exception as exc:
            log.warning("AOD music settings read failed: %r", exc)
            return MusicSettings()

    def tick(self) -> TickResult:
        music = self._music()
        kind: Optional[str] = None
        if music.aod_during_music:
            kind = self._playing_kind()          # the one player read of this tick
            playing = kind is not None
        else:
            playing = bool(self._is_playing())
        ringing = self._read_ringing() is not None
        now = self._now()

        close = policy.should_close_on_playback(self._auto_opened, self._yield_to_playback(), playing,
                                                ringing, playing_kind=kind,
                                                aod_during_music=music.aod_during_music)
        reset = False
        if policy.wants_inhibit(True, playing, ringing, playing_kind=kind,
                                aod_during_music=music.aod_during_music, screensaver=self._screensaver):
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

        return TickResult(close=close, offset=offset, reset_screensaver=reset, ringing=ringing, music=music,
                          playing_kind=kind)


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

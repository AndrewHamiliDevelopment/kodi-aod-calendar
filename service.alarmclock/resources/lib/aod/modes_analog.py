"""AOD analog mode: pure hand maths and texture paths, plus the thin Kodi class that drives the controls.

Hands are drawn pointing up in 1080x1080 images; Kodi rotates a control about its centre, counter-clockwise,
so a clockwise angle is handed to Kodi as (360 - angle) % 360. No xbmc imports here (formats.KodiNames
imports xbmc lazily); the controls come from the window passed to AnalogMode.
"""
from __future__ import annotations

import math
import os
import traceback
from datetime import datetime, timedelta
from typing import Callable, Dict, Optional, Set, Tuple

from resources.lib import log
from resources.lib.aod import formats

FACES = ("classic", "minimal", "bold")
DEFAULT_FACE = "classic"
LAYERS = ("dial", "hour", "minute", "second", "cap")

ID_DIAL, ID_HOUR, ID_MINUTE, ID_SECOND, ID_CAP, ID_DATE = 9101, 9102, 9103, 9104, 9105, 9106
_LAYER_IDS = {"dial": ID_DIAL, "hour": ID_HOUR, "minute": ID_MINUTE, "second": ID_SECOND, "cap": ID_CAP}
_HAND_IDS = {"hour": ID_HOUR, "minute": ID_MINUTE, "second": ID_SECOND}

MIN_STEP_DEGREES = 0.05            # smaller rotation changes are not worth a setAnimations call
GLIDE_MS = 1000
DATE_FORMAT = "dddd, d MMMM"


# --- pure ----------------------------------------------------------------------------------

def hand_angles(hour: int, minute: int, second: float, smooth_seconds: bool) -> Tuple[float, float, float]:
    """(hour, minute, second) hand angles in degrees clockwise from 12; second is floored unless smooth."""
    sec = second if smooth_seconds else math.floor(second)
    return ((hour % 12) * 30 + minute * 0.5 + sec / 120.0, minute * 6 + sec * 0.1, sec * 6)


def kodi_rotation(clockwise_deg: float) -> float:
    """Kodi rotates counter-clockwise: the angle to hand to a rotate animation (0 for both 0 and 360)."""
    return (360.0 - clockwise_deg) % 360.0


def _circular_diff(a: float, b: float) -> float:
    d = abs(a - b) % 360.0
    return min(d, 360.0 - d)


def plan_hand_updates(now: datetime, show_seconds: bool, smooth_seconds: bool,
                      last: Dict[str, float]) -> Dict[str, float]:
    """The visible hands whose Kodi rotation moved by >= MIN_STEP_DEGREES since `last` (merge it back)."""
    second = now.second + (now.microsecond / 1e6 if smooth_seconds else 0.0)
    hour_deg, minute_deg, second_deg = hand_angles(now.hour, now.minute, second, smooth_seconds)
    wanted = {"hour": kodi_rotation(hour_deg), "minute": kodi_rotation(minute_deg)}
    if show_seconds:
        wanted["second"] = kodi_rotation(second_deg)
    changed = {}
    for name, deg in wanted.items():
        previous = last.get(name)
        if previous is None or _circular_diff(previous, deg) >= MIN_STEP_DEGREES:
            changed[name] = deg
    return changed


def face_texture_paths(addon_dir: str, face: str) -> Dict[str, str]:
    if face not in FACES:
        raise ValueError("unknown analog face: %r" % (face,))
    base = os.path.join(addon_dir, "resources", "media", "analog", face)
    return {layer: os.path.join(base, layer + ".png") for layer in LAYERS}


def date_text(now: datetime, names: formats.Names) -> str:
    return formats.format_date(now.date(), DATE_FORMAT, names)


def _animation(start: float, end: float, ms: int):
    return [("conditional", "effect=rotate start=%.1f end=%.1f center=auto time=%d condition=true"
             % (start, end, ms))]


def _glide_end(previous: float, new: float) -> float:
    """`new` expressed as previous + the shorter signed way round (may fall outside 0..360)."""
    delta = (new - previous) % 360.0
    if delta > 180.0:
        delta -= 360.0
    return previous + delta


# --- Kodi ----------------------------------------------------------------------------------

class AnalogMode:
    """Draws the analog clock into the window's controls 9101-9106 (all decisions are in the pure part)."""

    def __init__(self, window, cfg: dict, addon_dir: str = "",
                 names: Optional[formats.Names] = None):
        self._window = window
        self._cfg = dict(cfg)
        self._addon_dir = addon_dir
        self._names = names
        self._last: Dict[str, float] = {}
        self._last_date: Optional[str] = None
        self._failing: Set[str] = set()

    def _guard(self, what: str, fn: Callable[[], None]) -> bool:
        """Run fn; a failure is logged once per `what` until it succeeds again (the tick retries every second)."""
        try:
            fn()
        except Exception:
            if what not in self._failing:
                self._failing.add(what)
                log.error("analog %s failed: %s", what, traceback.format_exc())
            return False
        self._failing.discard(what)
        return True

    def apply(self, cfg: dict) -> None:
        self._cfg = dict(cfg)
        self._last = {}
        self._last_date = None
        face = self._cfg.get("face")
        if face not in FACES:
            log.warning("unknown analog face %r, using %s", face, DEFAULT_FACE)
            face = DEFAULT_FACE
        paths = face_texture_paths(self._addon_dir, face)
        tint = "FF" + str(self._cfg.get("hand_color", "#FFFFFF"))[1:].upper()
        show_seconds = bool(self._cfg.get("show_seconds"))
        for layer in LAYERS:
            cid = _LAYER_IDS[layer]

            def draw(layer=layer, cid=cid):
                control = self._window.getControl(cid)
                control.setImage(paths[layer])
                if layer != "dial":
                    control.setColorDiffuse(tint)
                if layer in ("second", "cap"):
                    control.setVisible(show_seconds)

            self._guard(layer + " texture", draw)
        self._guard("date visibility",
                    lambda: self._window.getControl(ID_DATE).setVisible(bool(self._cfg.get("show_date"))))

    def tick(self, now: datetime) -> None:
        show_seconds = bool(self._cfg.get("show_seconds"))
        smooth = bool(self._cfg.get("smooth_seconds"))
        glide = show_seconds and smooth
        # A gliding second hand is planned separately (it targets now + 1 s), the others as usual.
        updates = plan_hand_updates(now, show_seconds and not glide, smooth, self._last)
        for name, deg in updates.items():
            self._rotate(name, _animation(deg, deg, 0), deg)
        if glide:
            self._glide_second(now)
        if self._cfg.get("show_date"):
            self._tick_date(now)

    def _rotate(self, name: str, animations, remember: float) -> None:
        def rotate():
            self._window.getControl(_HAND_IDS[name]).setAnimations(animations)

        if self._guard(name + " hand", rotate):
            self._last[name] = remember

    def _glide_second(self, now: datetime) -> None:
        """Glide the second hand from where the last glide ended to its angle one second from now."""
        ahead = now + timedelta(seconds=GLIDE_MS / 1000.0)
        target = kodi_rotation(hand_angles(ahead.hour, ahead.minute,
                                           ahead.second + ahead.microsecond / 1e6, True)[2])
        previous = self._last.get("second")
        if previous is not None and _circular_diff(previous, target) < MIN_STEP_DEGREES:
            return                                          # a repeated tick must not restart the glide
        if previous is None:                                # first tick: start from the hand's current angle
            previous = kodi_rotation(hand_angles(now.hour, now.minute,
                                                 now.second + now.microsecond / 1e6, True)[2])
        self._rotate("second", _animation(previous, _glide_end(previous, target), GLIDE_MS), target)

    def _tick_date(self, now: datetime) -> None:
        if self._names is None:
            self._names = formats.KodiNames()
        text = date_text(now, self._names)
        if text != self._last_date:
            def label():
                self._window.getControl(ID_DATE).setLabel(formats.neutralise_label(text))

            if self._guard("date label", label):
                self._last_date = text

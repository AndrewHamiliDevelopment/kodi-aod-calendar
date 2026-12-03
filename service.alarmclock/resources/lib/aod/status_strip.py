"""The Claude status strip: one or two short lines at the bottom right of the AOD (spec section 16.9).

Two parts, like the music band (`music_band.py`):
 * `plan_strip` is pure: the `claude_summary.Summary` the service published (or None) and the current time in, a
   `StripView` (what to show) out;
 * `StatusStrip` applies a view to the window's XML controls (group 9410 of aod.xml) and only touches Kodi when something
   changed, so a steady tick makes no control call. It reads the summary through the injected `read_status`
   (`ipc.read_claude_status`: one property read and a parse of at most 512 bytes) on the window's own once-a-second tick;
   there is no thread, no network and nothing that can block.

The group lives inside root group 9000, so it is shifted by the burn-in offset and dimmed with all other XML content
(in digital and custom mode the layer renderer's own overlay covers it), and its `<visible>` condition hides it while an
alarm rings. Nothing here fails the clock: every Kodi call is guarded, a failure is logged once until it recovers, and the
write is retried on the next tick.

What may appear on the TV: fixed English templates, integers, the short cleaned agent aliases and a time of day. Never the
bridge URL, the token, the bridge's own failure text (`Summary.code`) or anything else the bridge sent.
"""
from __future__ import annotations

import traceback
from dataclasses import dataclass
from datetime import datetime
from typing import Callable, List, Optional, Set

from resources.lib import bridge_model, log
from resources.lib.aod import formats
from resources.lib.claude_summary import OFFLINE, OK, SOURCE, Summary

ID_GROUP = 9410       # group: visible while the Window property `claude_strip` is true and no alarm rings
ID_MAIN = 9411        # label: "Claude: 1 needs you · 2 working", coloured by urgency
ID_DETAIL = 9412      # label: the agents that need you, or the reason for a missing answer
PROPERTY = "claude_strip"

# Geometry in root-group coordinates (1920x1080). It mirrors the music band (x 96 to 656, y 930 to 1018) on the right: the
# same two rows, inside the safe area (x <= 1824, y <= 1026), below the calendar's color key (ends at 930), and right of the
# analog dial, whose opaque pixels end at x 1259 in the first row and x 1216 in the second (the band's x 656 is 1920 - 1264).
LEFT, WIDTH = 1264, 560                       # the right edge, 1824, is the right edge of the safe area
MAIN_TOP, DETAIL_TOP, LINE_HEIGHT = 930, 974, 44

# Text budget. Font37 is about 17 px per character on average (an estimate, device check in spec 16.9): 32 characters need
# about 544 px of the 560. The label truncates what still does not fit, at its end, so the urgent start of a line stays.
CHAR_PX = 17
MAX_CHARS = WIDTH // CHAR_PX                  # 32
TEXT_CAP = 200                                # safety cap for `bridge_model.clean_text`; every shown line is far shorter

# Colors (ARGB). Urgency decides the main line; the quiet and the unknown states are dimmer than the working one.
AMBER = "FFFFD000"        # something needs you (the same amber as the focused ringing button)
RED = "FFFF5A4F"          # something failed
WHITE = "FFFFFFFF"        # agents are working
QUIET = "B3FFFFFF"        # nothing needs attention (done, idle, stopped, no agents)
DIM = "80FFFFFF"          # no answer, or the bridge's source is unknown
DETAIL_DIM = "99FFFFFF"   # the second line when it is not about agents that need you

PREFIX = "Claude: "
SEP = " · "          # " · "
# (state, wording) in the order of urgency. `stopped` is not here: see `_segments`.
SEGMENTS = (("needs_you", "needs you"), ("failed", "failed"), ("working", "working"), ("done", "done"), ("idle", "idle"))

IDLE = "idle"                       # source ok and no agent at all: a real empty list is genuine idle
UNKNOWN = "status unknown"          # source `source`: never idle, never zero counts
OFFLINE_TEXT = "offline"
CHECK_SETTINGS = "check bridge settings"
# Failures only a settings change fixes. `bridge_model.CONFIG_REASONS` plus the certificate error (checked by a test).
SETTINGS_REASONS = frozenset(bridge_model.CONFIG_REASONS) | {bridge_model.TLS_ERROR}
# One short fixed phrase per other failure code (the fixed sentences of `bridge_model.explain` are too long for one line).
REASON_PHRASES = {
    bridge_model.RATE_LIMITED: "rate limited",
    bridge_model.SERVER_ERROR: "bridge error",
    bridge_model.UNREACHABLE: "unreachable",
    bridge_model.TIMEOUT: "no answer",
    bridge_model.BAD_RESPONSE: "unexpected answer",
    bridge_model.TOO_LARGE: "answer too large",
    bridge_model.ABORTED: "cancelled",
}
DEFAULT_REASON = "no usable answer"
# What `Summary.why` says about a source that has nothing usable.
SOURCE_PHRASES = {
    "error": "bridge source error",
    "off": "bridge source is off",
    "degraded": "bridge source degraded",
    "unknown": "no data from the bridge",
}
DEGRADED_HINT = "bridge source degraded"
MAX_DAYS_AGO = 99


@dataclass(frozen=True)
class StripView:
    visible: bool = False
    main: str = ""
    detail: str = ""
    color: str = ""           # color of the main line
    detail_color: str = ""


def _label(text: str, limit: int = TEXT_CAP) -> str:
    """Text for a Kodi label, whatever its origin: control, zero-width and bidirectional characters become spaces, brackets
    become parentheses (no `[COLOR]` or `$INFO[...]` can be injected), whitespace collapses. The same guard as the music
    band (`formats.neutralise_label`) and the bridge model (`clean_text`), applied once more to every line shown."""
    return formats.neutralise_label(bridge_model.clean_text(text, limit))


def _fit(text: str, limit: int = MAX_CHARS) -> str:
    return text if len(text) <= limit else text[:max(0, limit - 3)].rstrip() + "..."


def _segments(summary: Summary) -> List[str]:
    """"1 needs you", "2 working", ... in order of urgency, zero counts left out. Stopped agents are inert, so they are
    named only when nothing else is left; no agent at all is "idle" (the source is ok, so the list is really empty)."""
    parts = []
    for state, word in SEGMENTS:
        count = summary.count(state)
        if count:
            parts.append("%d %s" % (count, word))
    if not parts:
        stopped = summary.count("stopped")
        parts.append("%d stopped" % stopped if stopped else IDLE)
    return parts


def _main_line(parts: List[str]) -> str:
    """The prefix and as many whole segments as fit, most urgent first (the least urgent are the ones dropped)."""
    line = PREFIX + parts[0]
    for part in parts[1:]:
        if len(line + SEP + part) > MAX_CHARS:
            break
        line += SEP + part
    return _fit(line)


def _ok_color(summary: Summary) -> str:
    if summary.count("needs_you"):
        return AMBER
    if summary.count("failed"):
        return RED
    if summary.count("working"):
        return WHITE
    return QUIET


def _names(summary: Summary) -> str:
    """The aliases of the agents that need you, as many as fit ("Docs, Home Server +1"); "" when none is known."""
    needs = summary.count("needs_you")
    names = [_label(alias, bridge_model.ALIAS_MAX) for alias, state in summary.agents if state == "needs_you"]
    names = [name for name in names if name]
    shown: List[str] = []
    for name in names:
        rest = needs - len(shown) - 1
        text = ", ".join(shown + [name]) + (" +%d" % rest if rest > 0 else "")
        if len(text) > MAX_CHARS:
            break
        shown.append(name)
    if not shown:
        return _fit(names[0]) if names else ""
    rest = needs - len(shown)
    return ", ".join(shown) + (" +%d" % rest if rest > 0 else "")


def _last_ok(stamp: Optional[str], now: datetime) -> str:
    """"last ok 10:15", "last ok yesterday", "last ok 3 days ago"; "" without a usable time (or a time in the future)."""
    try:
        moment = datetime.strptime(stamp, "%Y-%m-%dT%H:%M")
    except (TypeError, ValueError):
        return ""
    days = (now.date() - moment.date()).days
    if days == 0 and moment <= now.replace(second=0, microsecond=0):
        return "last ok %02d:%02d" % (moment.hour, moment.minute)
    if days == 1:
        return "last ok yesterday"
    if 2 <= days <= MAX_DAYS_AGO:
        return "last ok %d days ago" % days
    return ""


def _reason_phrase(reason: Optional[str]) -> str:
    if reason in SETTINGS_REASONS:
        return CHECK_SETTINGS
    return REASON_PHRASES.get(reason, DEFAULT_REASON)


def plan_strip(summary: Optional[Summary], now: datetime) -> StripView:
    """What the strip shows for the published summary. Hidden when there is none (the feature is off or the display is not
    open), and for anything that is not a `Summary`. The time is only used for the "last ok" part of an offline line."""
    if not isinstance(summary, Summary):
        return StripView()
    status = summary.status
    if status == OK:
        color = _ok_color(summary)
        names = _names(summary)
        if names:
            detail, detail_color = names, color
        elif summary.why == "degraded":
            detail, detail_color = DEGRADED_HINT, DETAIL_DIM
        else:
            detail, detail_color = "", DETAIL_DIM
        return StripView(True, _label(_main_line(_segments(summary))), _label(detail), color, detail_color)
    if status == SOURCE:
        detail = SOURCE_PHRASES.get(summary.why, SOURCE_PHRASES["unknown"])
        return StripView(True, _label(PREFIX + UNKNOWN), _label(detail), DIM, DETAIL_DIM)
    if status == OFFLINE:
        detail = _reason_phrase(summary.why)
        seen = _last_ok(summary.last_ok, now)
        if seen and len(detail + SEP + seen) <= MAX_CHARS:
            detail += SEP + seen
        return StripView(True, _label(PREFIX + OFFLINE_TEXT), _label(detail), DIM, DETAIL_DIM)
    return StripView()


class StatusStrip:
    def __init__(self, window, read_status: Callable[[], Optional[Summary]],
                 now: Callable[[], datetime] = datetime.now):
        self._window = window
        self._read_status = read_status
        self._now = now
        self._failing: Set[str] = set()
        self._view = StripView()
        self._forget(shown=False)

    def _forget(self, shown: Optional[bool]) -> None:
        """What the controls hold. `shown` False: known hidden (a fresh window); None: unknown (rebuilt window)."""
        self._prop: Optional[bool] = shown
        self._main: Optional[tuple] = None        # (text, color) of the main label
        self._detail: Optional[tuple] = None

    # --- per tick ----------------------------------------------------------------------------------------

    def tick(self, ringing: bool) -> None:
        """Read the summary and apply the plan; never raises. While an alarm rings nothing is read and the strip is hidden."""
        try:
            view = StripView()
            if not ringing:
                view = plan_strip(self._read(), self._now())
            self._apply(view)
        except Exception:  # noqa: BLE001
            log.error("AOD Claude strip tick failed: %s", traceback.format_exc())

    def reset(self) -> None:
        """The window's controls may have been rebuilt: forget what they hold and draw the current view again."""
        self._forget(shown=None)
        try:
            self._apply(self._view)
        except Exception:  # noqa: BLE001
            log.error("AOD Claude strip reset failed: %s", traceback.format_exc())

    # --- internals ---------------------------------------------------------------------------------------

    def _read(self) -> Optional[Summary]:
        try:
            return self._read_status()
        except Exception as exc:  # noqa: BLE001
            log.debug("Claude strip: status read failed: %r", exc)
            return None

    def _guard(self, key: str, fn: Callable[[], None]) -> bool:
        """Run one Kodi write; False (logged once per key until it works again) when it failed."""
        try:
            fn()
        except Exception:  # noqa: BLE001
            if key not in self._failing:
                self._failing.add(key)
                log.error("AOD Claude strip %s failed: %s", key, traceback.format_exc())
            return False
        self._failing.discard(key)
        return True

    def _apply(self, view: StripView) -> None:
        self._view = view
        win = self._window
        if view.visible:
            main = (view.main, view.color)
            if main != self._main:
                if self._guard("main", lambda: win.getControl(ID_MAIN).setLabel(view.main, textColor=view.color)):
                    self._main = main
            detail = (view.detail, view.detail_color)
            if detail != self._detail:
                if self._guard("detail", lambda: win.getControl(ID_DETAIL).setLabel(view.detail,
                                                                                     textColor=view.detail_color)):
                    self._detail = detail
        if view.visible != self._prop:
            if self._guard("property", lambda: win.setProperty(PROPERTY, "true" if view.visible else "")):
                self._prop = view.visible

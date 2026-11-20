"""Pure text formats for the AOD: time, date, next-alarm and snooze lines, font choice.

Kodi's own System.Time/Date tokens are quirky (they reject commas), so the text is built here.
`KodiNames` is the only part that needs Kodi, and it imports xbmc lazily.
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Optional, Tuple

from typing import Protocol, runtime_checkable


@runtime_checkable
class Names(Protocol):
    """Localized calendar names. Weekday index 0 = Monday; month index 0 = January."""

    def weekday_long(self, i: int) -> str: ...

    def weekday_short(self, i: int) -> str: ...

    def month_long(self, i: int) -> str: ...

    def month_short(self, i: int) -> str: ...


class _EnglishNames:
    _WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
    _MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August",
               "September", "October", "November", "December")

    def weekday_long(self, i: int) -> str:
        return self._WEEKDAYS[i]

    def weekday_short(self, i: int) -> str:
        return self._WEEKDAYS[i][:3]

    def month_long(self, i: int) -> str:
        return self._MONTHS[i]

    def month_short(self, i: int) -> str:
        return self._MONTHS[i][:3]


ENGLISH: Names = _EnglishNames()


class KodiNames:
    """Names from Kodi's own localized strings (ids 11-17, 41-47, 21-32, 51-62)."""

    def weekday_long(self, i: int) -> str:
        import xbmc
        return xbmc.getLocalizedString(11 + i)

    def weekday_short(self, i: int) -> str:
        import xbmc
        return xbmc.getLocalizedString(41 + i)

    def month_long(self, i: int) -> str:
        import xbmc
        return xbmc.getLocalizedString(21 + i)

    def month_short(self, i: int) -> str:
        import xbmc
        return xbmc.getLocalizedString(51 + i)


def neutralise_label(text) -> str:
    """Text for a Kodi label with `[` and `]` replaced by `(` and `)`: no value (a title, a custom text, an alarm name)
    can then inject label markup such as [COLOR red], [B] or $INFO[...]. Anything that is not a string is ""."""
    if not isinstance(text, str):
        return ""
    return text.replace("[", "(").replace("]", ")")


def format_time(now: datetime, time_format: str, show_seconds: bool) -> Tuple[str, str]:
    """Return (digits, suffix): ("06:30", "") for 24h, ("6:05:09", "PM") for 12h."""
    if time_format == "24h":
        hour, suffix = "%02d" % now.hour, ""
    elif time_format == "12h":
        hour, suffix = str(now.hour % 12 or 12), "AM" if now.hour < 12 else "PM"
    else:
        raise ValueError("unknown time_format: %r" % (time_format,))
    text = "%s:%02d" % (hour, now.minute)
    if show_seconds:
        text += ":%02d" % now.second
    return text, suffix


_TOKENS = ("dddd", "ddd", "dd", "d", "MMMM", "MMM", "MM", "M", "yyyy", "yy")


def _expand(token: str, day: date, names: Names) -> str:
    if token == "dddd":
        return names.weekday_long(day.weekday())
    if token == "ddd":
        return names.weekday_short(day.weekday())
    if token == "dd":
        return "%02d" % day.day
    if token == "d":
        return str(day.day)
    if token == "MMMM":
        return names.month_long(day.month - 1)
    if token == "MMM":
        return names.month_short(day.month - 1)
    if token == "MM":
        return "%02d" % day.month
    if token == "M":
        return str(day.month)
    if token == "yyyy":
        return "%04d" % day.year
    return "%02d" % (day.year % 100)


def format_date(day: date, fmt: str, names: Names) -> str:
    """Format `day` with tokens dddd ddd dd d MMMM MMM MM M yyyy yy (case-sensitive, longest first).

    'single quoted' text is literal ('' inside quotes is one quote; an unterminated quote makes the
    rest literal). Every other character is literal.
    """
    out = []
    i, n = 0, len(fmt)
    while i < n:
        ch = fmt[i]
        if ch == "'":
            j = i + 1
            closed = False
            while j < n:
                if fmt[j] == "'":
                    if j + 1 < n and fmt[j + 1] == "'":
                        out.append("'")
                        j += 2
                        continue
                    closed = True
                    break
                out.append(fmt[j])
                j += 1
            i = j + 1 if closed else n
            continue
        for token in _TOKENS:
            if fmt.startswith(token, i):
                out.append(_expand(token, day, names))
                i += len(token)
                break
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def format_next_alarm(nxt: Optional[Tuple[str, datetime]], names: Names) -> str:
    """"Alarm Mon 06:30" (always 24-hour), or "" when there is no next alarm."""
    if nxt is None:
        return ""
    fire_at = nxt[1]
    return "Alarm " + names.weekday_short(fire_at.weekday()) + " " + fire_at.strftime("%H:%M")


def format_snooze(until: Optional[datetime]) -> str:
    """"Snoozed until 06:39", or "" when not snoozed."""
    if until is None:
        return ""
    return "Snoozed until " + until.strftime("%H:%M")


def font_for_px(px: int) -> str:
    """Skin font name for a pixel size (another skin falls back to its default font)."""
    if px <= 37:
        return "font37"
    if px <= 45:
        return "font45"
    if px <= 52:
        return "font52_title"
    if px <= 60:
        return "font60"
    return "font_clock"

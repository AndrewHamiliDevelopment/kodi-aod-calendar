"""Pure-Python alarm scheduling on naive local wall-clock datetimes.

Days are stepped as dates (timedelta(days=1) then recombined with the time), never by
adding 24 hours to a datetime, so DST and midnight rollover stay correct.
ISO weekdays: 1 = Monday .. 7 = Sunday.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import List, Optional, Tuple

# A loop that has not ticked for longer than this is considered to have been asleep.
ASLEEP_GAP = timedelta(seconds=120)


@dataclass(frozen=True)
class Fire:
    alarm_id: str
    fire_at: datetime


def _alarm_time(alarm: dict) -> time:
    hh, mm = alarm["time"].split(":")
    return time(int(hh), int(mm))


def _one_shot_date(alarm: dict) -> Optional[date]:
    value = alarm.get("one_shot_date")
    if not value:
        return None
    return date.fromisoformat(value)


def _real_elapsed(earlier: datetime, later: datetime) -> timedelta:
    """Wall-clock difference minus the change in local UTC offset (the local zone, naive inputs)."""
    offset_change = later.astimezone().utcoffset() - earlier.astimezone().utcoffset()
    return (later - earlier) - offset_change


def fires_on(alarm: dict, day: date) -> bool:
    """True if the alarm is scheduled on this calendar day (enabled flag is not considered)."""
    one_shot = _one_shot_date(alarm)
    if one_shot is not None:
        return day == one_shot
    return day.isoweekday() in alarm.get("days", [])


def next_fire(alarm: dict, after: datetime) -> Optional[datetime]:
    """Earliest fire time strictly after `after`, or None (disabled, or one-shot already past)."""
    if not alarm.get("enabled", True):
        return None
    at = _alarm_time(alarm)
    one_shot = _one_shot_date(alarm)
    if one_shot is not None:
        candidate = datetime.combine(one_shot, at)
        return candidate if candidate > after else None
    day = after.date()
    for _ in range(8):  # today plus a full week covers every weekday pattern
        if fires_on(alarm, day):
            candidate = datetime.combine(day, at)
            if candidate > after:
                return candidate
        day = day + timedelta(days=1)
    return None


def next_alarm(alarms: List[dict], now: datetime) -> Optional[Tuple[str, datetime]]:
    """Earliest (alarm_id, fire_at) strictly after `now` among enabled alarms, or None."""
    best: Optional[Tuple[str, datetime]] = None
    for alarm in alarms:
        fire_at = next_fire(alarm, now)
        if fire_at is not None and (best is None or fire_at < best[1]):
            best = (alarm["id"], fire_at)
    return best


def due_fires(alarms: List[dict], last_check: datetime, now: datetime,
              grace_minutes: int) -> Tuple[List[Fire], List[Fire]]:
    """Occurrences in (last_check, now] split into (to_fire, skipped_late).

    An occurrence is skipped-late only if it is more than `grace_minutes` old and the gap
    since `last_check` exceeds 120 s, measured as real elapsed time (wall-clock difference
    corrected for any UTC-offset change), so a DST jump of a running loop is not "asleep".
    """
    if now <= last_check:
        return [], []
    grace = timedelta(minutes=grace_minutes)
    was_asleep = _real_elapsed(last_check, now) > ASLEEP_GAP
    to_fire: List[Fire] = []
    skipped: List[Fire] = []
    for alarm in alarms:
        cursor = last_check
        while True:
            fire_at = next_fire(alarm, cursor)
            if fire_at is None or fire_at > now:
                break
            fire = Fire(alarm["id"], fire_at)
            if was_asleep and now - fire_at > grace:
                skipped.append(fire)
            else:
                to_fire.append(fire)
            cursor = fire_at
    key = lambda f: (f.fire_at, f.alarm_id)  # noqa: E731
    return sorted(to_fire, key=key), sorted(skipped, key=key)

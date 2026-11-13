from __future__ import annotations

from datetime import date

from resources.lib.scheduler import due_fires, fires_on, next_alarm, next_fire
from tests.helpers import T, make_alarm

EVERY_DAY = [1, 2, 3, 4, 5, 6, 7]


def test_next_fire_skips_weekend():  # 2026-11-13 is a Friday
    a = make_alarm(time="06:30", days=[1, 2, 3, 4, 5])
    assert next_fire(a, T(2026, 11, 13, 7, 0)) == T(2026, 11, 16, 6, 30)


def test_next_fire_is_strictly_after():
    a = make_alarm(time="06:30", days=[5])
    assert next_fire(a, T(2026, 11, 13, 6, 30)) == T(2026, 11, 20, 6, 30)


def test_midnight_rollover():
    a = make_alarm(time="00:05", days=EVERY_DAY)
    assert next_fire(a, T(2026, 11, 13, 23, 59)) == T(2026, 11, 14, 0, 5)


def test_one_shot_and_disabled():
    a = make_alarm(time="07:00", days=[], one_shot_date="2026-11-14")
    assert next_fire(a, T(2026, 11, 13, 9)) == T(2026, 11, 14, 7, 0)
    assert next_fire(a, T(2026, 11, 14, 7, 1)) is None
    assert next_fire(make_alarm(enabled=False), T(2026, 11, 13)) is None


def test_fires_on():
    assert fires_on(make_alarm(days=[1]), date(2026, 11, 16))
    assert not fires_on(make_alarm(days=[1]), date(2026, 11, 17))


def test_due_fire_within_window():
    a = make_alarm(time="06:30", days=EVERY_DAY)
    to_fire, skipped = due_fires([a], T(2026, 11, 14, 6, 29, 59), T(2026, 11, 14, 6, 30, 0), 5)
    assert [f.fire_at for f in to_fire] == [T(2026, 11, 14, 6, 30)] and skipped == []


def test_missed_while_asleep_is_skipped_beyond_grace():
    a = make_alarm(time="06:30", days=EVERY_DAY)
    to_fire, skipped = due_fires([a], T(2026, 11, 14, 3, 0), T(2026, 11, 14, 6, 40), 5)
    assert to_fire == [] and len(skipped) == 1


def test_woke_within_grace_still_fires():
    a = make_alarm(time="06:30", days=EVERY_DAY)
    to_fire, _ = due_fires([a], T(2026, 11, 14, 3, 0), T(2026, 11, 14, 6, 33), 5)
    assert len(to_fire) == 1


def test_dst_spring_forward_gap_still_fires(us_eastern):  # wall clock jumps 01:59:59 -> 03:00:00 while running
    a = make_alarm(time="02:30", days=EVERY_DAY)
    to_fire, skipped = due_fires([a], T(2026, 3, 8, 1, 59, 59), T(2026, 3, 8, 3, 0, 0), 5)
    assert len(to_fire) == 1 and skipped == []


def test_clock_goes_backwards_returns_nothing():  # DST fall-back / NTP step
    a = make_alarm(time="01:30", days=EVERY_DAY)
    assert due_fires([a], T(2026, 11, 1, 1, 59, 59), T(2026, 11, 1, 1, 0, 0), 5) == ([], [])


def test_next_alarm_picks_earliest():
    a, b = make_alarm(id="a", time="08:00"), make_alarm(id="b", time="07:00")
    assert next_alarm([a, b], T(2026, 11, 16, 6, 0))[0] == "b"


def test_one_hour_sleep_is_not_mistaken_for_dst(us_eastern):
    a = make_alarm(time="06:30", days=EVERY_DAY)
    to_fire, skipped = due_fires([a], T(2026, 11, 14, 5, 39, 59), T(2026, 11, 14, 6, 40, 0), 5)
    assert to_fire == [] and len(skipped) == 1


def test_sleep_across_spring_forward_is_still_asleep(us_eastern):
    a = make_alarm(time="02:30", days=EVERY_DAY)
    to_fire, skipped = due_fires([a], T(2026, 3, 8, 0, 59, 59), T(2026, 3, 8, 4, 0, 0), 5)
    assert to_fire == [] and len(skipped) == 1

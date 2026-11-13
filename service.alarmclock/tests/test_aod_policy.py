from __future__ import annotations

from resources.lib.aod import policy


def test_auto_open_only_when_idle_long_enough_and_nothing_plays():
    assert policy.should_auto_open(False, 600, 5, False) is True
    assert policy.should_auto_open(True, 600, 5, False) is False        # playing
    assert policy.should_auto_open(False, 100, 5, False) is False       # not idle long enough
    assert policy.should_auto_open(False, 600, 0, False) is False       # setting off
    assert policy.should_auto_open(False, 600, 5, True) is False        # already open


def test_auto_open_edge_cases():
    assert policy.should_auto_open(False, 300, 5, False) is True        # exactly at the threshold
    assert policy.should_auto_open(False, 299.9, 5, False) is False
    assert policy.should_auto_open(False, 10_000, 0, False) is False    # setting 0 means off
    assert policy.should_auto_open(False, 10_000, -3, False) is False   # negative setting is off too
    assert policy.should_auto_open(False, -5, 5, False) is False        # negative idle time
    assert policy.should_auto_open(False, 0, 1, False) is False


def test_closes_only_auto_opened_when_playback_starts_and_not_ringing():
    assert policy.should_close_on_playback(True, True, True, False) is True
    assert policy.should_close_on_playback(False, True, True, False) is False   # user opened it: stays
    assert policy.should_close_on_playback(True, False, True, False) is False   # yield disabled
    assert policy.should_close_on_playback(True, True, True, True) is False     # the alarm itself is playing
    assert policy.should_close_on_playback(True, True, False, False) is False


def test_inhibit_only_while_open_and_idle_or_ringing():
    assert policy.wants_inhibit(True, False, False) and not policy.wants_inhibit(True, True, False)
    assert policy.wants_inhibit(True, True, True)                     # the alarm itself is playing: keep the screen awake
    assert not policy.wants_inhibit(False, False, False) and not policy.wants_inhibit(False, True, True)
    assert policy.wants_inhibit(True, False, True)


def test_burn_in_is_bounded_deterministic_and_moves():
    pts = [policy.burn_in_offset(m) for m in range(1440)]
    assert all(abs(x) <= 8 and abs(y) <= 8 for x, y in pts) and pts == [policy.burn_in_offset(m) for m in range(1440)]
    assert all(pts[i] != pts[i + 1] for i in range(1439))


def test_burn_in_wanders_over_many_positions():
    assert len({policy.burn_in_offset(m) for m in range(1440)}) >= 50


def test_burn_in_respects_a_custom_radius():
    for radius in (0, 1, 3, 20):
        pts = [policy.burn_in_offset(m, radius) for m in range(1440)]
        assert all(abs(x) <= radius and abs(y) <= radius for x, y in pts)
    pts = [policy.burn_in_offset(m, 3) for m in range(100)]
    assert all(pts[i] != pts[i + 1] for i in range(99))

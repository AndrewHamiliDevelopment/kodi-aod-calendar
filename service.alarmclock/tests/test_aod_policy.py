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


# --- AOD during music (Task 24b) ---------------------------------------------------------------

import pytest  # noqa: E402


@pytest.mark.parametrize("kind,flag,playing,expected", [
    (None, False, False, True), (None, True, False, True),
    ("audio", False, True, False), ("audio", True, True, True),
    ("video", False, True, False), ("video", True, True, False),
])
def test_auto_open_with_the_music_flag(kind, flag, playing, expected):
    assert policy.should_auto_open(playing, 600, 5, False, playing_kind=kind, aod_during_music=flag) is expected


def test_auto_open_music_still_needs_idle_setting_and_a_closed_window():
    kw = dict(playing_kind="audio", aod_during_music=True)
    assert policy.should_auto_open(True, 100, 5, False, **kw) is False
    assert policy.should_auto_open(True, 600, 0, False, **kw) is False
    assert policy.should_auto_open(True, 600, 5, True, **kw) is False


def test_auto_open_flag_is_ignored_when_the_kind_is_not_given():
    assert policy.should_auto_open(True, 600, 5, False, aod_during_music=True) is False


@pytest.mark.parametrize("auto,yield_cfg,playing,ringing,kind,flag,expected", [
    (True, True, True, False, "audio", True, False),     # music keeps an auto-opened window
    (True, True, True, False, "audio", False, True),     # flag off: as today
    (True, True, True, False, "video", True, True),      # video always yields
    (True, True, True, False, "video", False, True),
    (True, False, True, False, "video", True, False),    # yield disabled
    (True, True, True, True, "video", True, False),      # the alarm itself
    (False, True, True, False, "video", True, False),    # manual stays
    (True, True, False, False, None, True, False),
    (True, True, True, False, None, True, True),         # kind unknown: yields
])
def test_close_on_playback_with_the_music_flag(auto, yield_cfg, playing, ringing, kind, flag, expected):
    assert policy.should_close_on_playback(auto, yield_cfg, playing, ringing, playing_kind=kind,
                                           aod_during_music=flag) is expected


import itertools  # noqa: E402


def expected_inhibit(window_open, is_playing, ringing, kind, flag):
    if not window_open:
        return False
    if not is_playing or ringing:
        return True
    return bool(flag and kind == "audio")        # the relaxed rule 5: hold the screensaver off during music


@pytest.mark.parametrize("window_open,kind,flag,ringing", list(itertools.product(
    (True, False), (None, "audio", "video"), (True, False), (True, False))))
def test_inhibit_matrix_with_the_music_flag(window_open, kind, flag, ringing):
    playing = kind is not None
    assert policy.wants_inhibit(window_open, playing, ringing, playing_kind=kind,
                                aod_during_music=flag) is expected_inhibit(window_open, playing, ringing, kind, flag)


def test_inhibit_during_music_needs_the_flag_the_audio_kind_and_an_open_window():
    assert policy.wants_inhibit(True, True, False, playing_kind="audio", aod_during_music=True) is True
    assert policy.wants_inhibit(True, True, False, playing_kind="audio", aod_during_music=False) is False
    assert policy.wants_inhibit(True, True, False, playing_kind="video", aod_during_music=True) is False
    assert policy.wants_inhibit(False, True, False, playing_kind="audio", aod_during_music=True) is False
    assert policy.wants_inhibit(True, True, False, aod_during_music=True) is False     # kind unknown: no hold


def test_inhibit_without_the_keywords_is_exactly_as_before():
    assert policy.wants_inhibit(True, True, False) is False


@pytest.mark.parametrize("window_open,kind,flag,ringing", list(itertools.product(
    (True, False), (None, "audio", "video"), (True, False), (True, False))))
def test_a_screensaver_window_never_inhibits(window_open, kind, flag, ringing):
    """Not while idle, not during music, not while ringing (the alarm wakes the screen itself)."""
    assert policy.wants_inhibit(window_open, kind is not None, ringing, playing_kind=kind,
                                aod_during_music=flag, screensaver=True) is False


def test_screensaver_false_is_the_default_and_changes_nothing():
    assert policy.wants_inhibit(True, False, False, screensaver=False) is True
    assert policy.wants_inhibit(True, True, True, screensaver=False) is True
    assert policy.wants_inhibit(True, False, False) is policy.wants_inhibit(True, False, False, screensaver=False)


def test_a_screensaver_window_yields_to_video_like_an_auto_opened_one():
    assert policy.should_close_on_playback(True, True, True, False, playing_kind="video") is True
    assert policy.should_close_on_playback(True, True, True, False, playing_kind="audio",
                                           aod_during_music=True) is False

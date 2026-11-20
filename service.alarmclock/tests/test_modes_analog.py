"""Analog AOD mode: pure hand maths and texture paths, plus AnalogMode against fake controls."""
from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path

import pytest

from resources.lib import config
from resources.lib.aod import formats, modes_analog
from resources.lib.aod.modes_analog import (AnalogMode, FACES, date_text, face_texture_paths, hand_angles,
                                            kodi_rotation, plan_hand_updates)

FIXTURE = Path(__file__).parent / "fixtures" / "angles.json"
CASES = json.loads(FIXTURE.read_text(encoding="utf-8"))
MEDIA_ANALOG = Path(__file__).resolve().parents[1] / "resources" / "media" / "analog"


# --- hand_angles / kodi_rotation ---------------------------------------------------------

def test_fixture_contains_the_required_cases():
    keys = {(c["h"], c["m"], c["s"], c["smooth"]) for c in CASES}
    for required in ((3, 0, 0, False), (12, 30, 0, False), (6, 15, 30, False), (6, 15, 30.5, True),
                     (12, 0, 0, False), (0, 0, 0, False), (11, 59, 59, False), (23, 59, 59, False),
                     (6, 0, 0, False), (9, 45, 15, False)):
        assert required in keys
    assert any(c["smooth"] and c["s"] != int(c["s"]) for c in CASES)


@pytest.mark.parametrize("case", CASES)
def test_hand_angles_fixture(case):
    got = hand_angles(case["h"], case["m"], case["s"], case["smooth"])
    assert got == pytest.approx(case["expect"])


def test_hand_angles_returns_a_three_tuple():
    assert len(hand_angles(1, 2, 3, False)) == 3


def test_second_is_floored_unless_smooth():
    assert hand_angles(6, 15, 30.5, False)[2] == 180
    assert hand_angles(6, 15, 30.5, True)[2] == pytest.approx(183)


def test_angles_stay_in_range_for_every_second_of_a_12_hour_span():
    for total in range(12 * 3600):
        h, rem = divmod(total, 3600)
        m, s = divmod(rem, 60)
        for angle in hand_angles(h, m, s, False):
            assert 0 <= angle < 360


def test_kodi_rotation_is_counter_clockwise():
    assert [kodi_rotation(d) for d in (0, 90, 180, 270, 45, 360)] == [0, 270, 180, 90, 315, 0]
    assert kodi_rotation(187.75) == pytest.approx(172.25)


def test_kodi_rotation_normalizes_zero_and_full_turn():
    assert kodi_rotation(0) == 0.0 and kodi_rotation(360) == 0.0
    assert str(kodi_rotation(360)) == "0.0"


# --- plan_hand_updates ---------------------------------------------------------------------

def at(h, m, s, us=0):
    return datetime(2026, 11, 16, h, m, s, us)


def run(now, last, show_seconds=True, smooth=False):
    updates = plan_hand_updates(now, show_seconds, smooth, last)
    last.update(updates)
    return updates


def test_first_call_returns_every_visible_hand():
    assert run(at(3, 0, 0), {}) == {"hour": 270.0, "minute": 0.0, "second": 0.0}


def test_first_call_without_seconds_omits_the_second_hand():
    assert set(run(at(3, 0, 0), {}, show_seconds=False)) == {"hour", "minute"}


def test_repeat_with_the_same_time_returns_nothing():
    last = {}
    run(at(3, 0, 0), last)
    assert run(at(3, 0, 0), last) == {}


def test_one_second_later_moves_the_second_hand_and_the_minute_hand_drifts():
    last = {}
    run(at(3, 0, 0), last)
    got = run(at(3, 0, 1), last)
    # the minute hand sweeps 0.1 degree per second (minute * 6 + second * 0.1), the hour hand barely moves
    assert set(got) == {"minute", "second"}
    assert got["second"] == pytest.approx(354.0)
    assert got["minute"] == pytest.approx(359.9)


def test_hour_hand_follows_after_enough_seconds():
    last = {}
    run(at(3, 0, 0), last)
    assert "hour" not in run(at(3, 0, 5), last)
    assert "hour" in run(at(3, 0, 6), last)      # 6 s = 0.05 degree


def test_minute_boundary_returns_hour_and_minute_but_not_an_unmoved_second_hand():
    last = {}
    run(at(3, 0, 0), last)
    got = run(at(3, 1, 0), last)
    assert set(got) == {"hour", "minute"}
    assert got["minute"] == pytest.approx(354.0) and got["hour"] == pytest.approx(269.5)


def test_show_seconds_false_never_returns_second():
    last = {}
    for s in range(0, 120):
        got = run(at(3, s // 60, s % 60), last, show_seconds=False)
        assert "second" not in got
    assert "second" not in last


def test_sub_second_changes_are_ignored_unless_smooth():
    last = {}
    run(at(3, 0, 0), last)
    assert run(at(3, 0, 0, 900000), last) == {}


def test_smooth_uses_sub_second_precision():
    last = {}
    run(at(3, 0, 0), last, smooth=True)
    got = run(at(3, 0, 0, 250000), last, smooth=True)
    assert got["second"] == pytest.approx(kodi_rotation(1.5))


def test_threshold_is_0_05_degrees():
    last = {"hour": 270.0, "minute": 0.0, "second": 0.0}
    below = plan_hand_updates(at(3, 0, 0, 400000), True, True, dict(last))   # minute 0.04 degree
    assert set(below) == {"second"}
    above = plan_hand_updates(at(3, 0, 0, 600000), True, True, dict(last))   # minute 0.06 degree
    assert set(above) == {"minute", "second"}


def test_threshold_uses_the_short_way_round_the_dial():
    got = plan_hand_updates(at(12, 0, 0), True, False,
                            {"hour": 0.0, "minute": 359.99, "second": 0.0})
    assert got == {}


def test_wrap_around_twelve_oclock():
    last = {}
    run(at(11, 59, 59), last)
    got = run(at(12, 0, 0), last)
    assert got == {"minute": 0.0, "second": 0.0}


# --- face_texture_paths / date_text ---------------------------------------------------------

def test_face_texture_paths():
    paths = face_texture_paths("/addon", "bold")
    assert set(paths) == {"dial", "hour", "minute", "second", "cap"}
    for name, path in paths.items():
        assert path == os.path.join("/addon", "resources", "media", "analog", "bold", name + ".png")


def test_unknown_face_raises():
    with pytest.raises(ValueError):
        face_texture_paths("/addon", "fancy")


def test_faces_constant_matches_the_config_validation():
    assert FACES == ("classic", "minimal", "bold")
    for face in FACES:
        cfg = config.validate({"aod": {"analog": {"face": face}}})
        assert cfg["aod"]["analog"]["face"] == face
    with pytest.raises(config.ConfigError):
        config.validate({"aod": {"analog": {"face": "fancy"}}})


def test_shipped_pngs_exist_for_every_face():
    for face in FACES:
        for path in face_texture_paths(str(MEDIA_ANALOG.parents[2]), face).values():
            assert os.path.isfile(path), path


def test_date_text_english():
    assert date_text(datetime(2026, 11, 13, 6, 0), formats.ENGLISH) == "Friday, 13 November"
    assert date_text(datetime(2026, 3, 2, 6, 0), formats.ENGLISH) == "Monday, 2 March"


# --- AnalogMode ----------------------------------------------------------------------------

class FakeControl:
    def __init__(self, fail=()):
        self.calls = []
        self.fail = set(fail)

    def _do(self, name, *args):
        if name in self.fail:
            raise RuntimeError("control failed: " + name)
        self.calls.append((name,) + args)

    def setImage(self, path):
        self._do("setImage", path)

    def setColorDiffuse(self, color):
        self._do("setColorDiffuse", color)

    def setVisible(self, flag):
        self._do("setVisible", flag)

    def setLabel(self, text):
        self._do("setLabel", text)

    def setAnimations(self, anims):
        self._do("setAnimations", anims)

    def named(self, name):
        return [c[1:] for c in self.calls if c[0] == name]


IDS = {"dial": 9101, "hour": 9102, "minute": 9103, "second": 9104, "cap": 9105, "date": 9106}


class FakeWindow:
    def __init__(self, **fails):
        self.controls = {cid: FakeControl(fails.get(name, ())) for name, cid in IDS.items()}

    def getControl(self, cid):
        return self.controls[cid]

    def ctl(self, name):
        return self.controls[IDS[name]]


def analog_cfg(**over):
    cfg = {"face": "classic", "show_seconds": True, "smooth_seconds": False, "hand_color": "#FFFFFF",
           "show_date": True}
    cfg.update(over)
    return cfg


def make(cfg=None, window=None):
    window = window or FakeWindow()
    mode = AnalogMode(window, cfg or analog_cfg(), addon_dir="/addon", names=formats.ENGLISH)
    mode.apply(mode_cfg(cfg))
    return mode, window


def mode_cfg(cfg):
    return cfg or analog_cfg()


def anim(start, end, time=0):
    return [("conditional", "effect=rotate start=%.1f end=%.1f center=auto time=%d condition=true"
             % (start, end, time))]


def test_apply_sets_textures_tints_and_visibility():
    mode, w = make(analog_cfg(face="bold", hand_color="#ff8800"))
    paths = face_texture_paths("/addon", "bold")
    for name in ("dial", "hour", "minute", "second", "cap"):
        assert w.ctl(name).named("setImage") == [(paths[name],)]
    assert w.ctl("dial").named("setColorDiffuse") == []
    for name in ("hour", "minute", "second", "cap"):
        assert w.ctl(name).named("setColorDiffuse") == [("FFFF8800",)]
    assert w.ctl("second").named("setVisible") == [(True,)]
    assert w.ctl("cap").named("setVisible") == [(True,)]
    assert w.ctl("date").named("setVisible") == [(True,)]


def test_apply_hides_second_hand_cap_and_date_when_disabled():
    mode, w = make(analog_cfg(show_seconds=False, show_date=False))
    assert w.ctl("second").named("setVisible") == [(False,)]
    assert w.ctl("cap").named("setVisible") == [(False,)]
    assert w.ctl("date").named("setVisible") == [(False,)]


def test_unknown_face_falls_back_to_classic_with_a_warning(monkeypatch):
    warned = []
    monkeypatch.setattr(modes_analog.log, "warning", lambda *a: warned.append(a))
    mode, w = make(analog_cfg(face="fancy"))
    assert w.ctl("dial").named("setImage") == [(face_texture_paths("/addon", "classic")["dial"],)]
    assert warned


def test_tick_applies_exact_rotation_strings():
    mode, w = make()
    mode.tick(at(3, 0, 0))
    assert w.ctl("hour").named("setAnimations") == [(anim(270.0, 270.0),)]
    assert w.ctl("minute").named("setAnimations") == [(anim(0.0, 0.0),)]
    assert w.ctl("second").named("setAnimations") == [(anim(0.0, 0.0),)]


def test_tick_only_touches_hands_that_moved():
    mode, w = make()
    mode.tick(at(3, 0, 0))
    mode.tick(at(3, 0, 0))
    assert len(w.ctl("second").named("setAnimations")) == 1
    mode.tick(at(3, 0, 1))
    assert len(w.ctl("second").named("setAnimations")) == 2
    assert w.ctl("second").named("setAnimations")[1] == (anim(354.0, 354.0),)
    assert len(w.ctl("hour").named("setAnimations")) == 1


def test_second_hand_is_not_driven_without_show_seconds():
    mode, w = make(analog_cfg(show_seconds=False))
    mode.tick(at(3, 0, 0))
    assert w.ctl("second").named("setAnimations") == []
    assert len(w.ctl("minute").named("setAnimations")) == 1


def test_apply_resets_the_remembered_rotations():
    mode, w = make()
    mode.tick(at(3, 0, 0))
    mode.apply(analog_cfg())
    mode.tick(at(3, 0, 0))
    for name in ("hour", "minute", "second"):
        assert len(w.ctl(name).named("setAnimations")) == 2


def test_smooth_second_hand_glides_to_the_angle_one_second_ahead():
    mode, w = make(analog_cfg(smooth_seconds=True))
    mode.tick(at(0, 0, 0))
    mode.tick(at(0, 0, 1))
    seconds = w.ctl("second").named("setAnimations")
    # 0:00:00.000 glides from 0 to the angle of 0:00:01 (6 degrees clockwise = Kodi 354, the short way is -6)
    assert seconds[0] == (anim(0.0, -6.0, 1000),)
    # the next tick continues from that end (354.0) towards the angle of 0:00:02 (Kodi 348)
    assert seconds[1] == (anim(354.0, 348.0, 1000),)


def test_after_a_smooth_tick_the_previous_end_is_the_rotation_at_now_plus_one_second():
    mode, w = make(analog_cfg(smooth_seconds=True))
    now = at(3, 7, 20, 400000)
    mode.tick(now)
    want = kodi_rotation(hand_angles(3, 7, 21.4, True)[2])
    assert mode._last["second"] == pytest.approx(want)
    (animation,) = w.ctl("second").named("setAnimations")[0]
    assert "end=%.1f " % want in animation[0][1] or "end=%.1f " % (want - 360) in animation[0][1]


def test_smooth_start_is_the_previous_end_not_the_clock_at_the_tick():
    mode, w = make(analog_cfg(smooth_seconds=True))
    mode.tick(at(3, 0, 10))
    mode.tick(at(3, 0, 11, 250000))                        # late tick: start stays at the previous end
    start = kodi_rotation(11 * 6)
    end = kodi_rotation(hand_angles(3, 0, 12.25, True)[2])
    assert w.ctl("second").named("setAnimations")[1] == (anim(start, end, 1000),)


def test_smooth_tick_twice_in_the_same_instant_does_not_restart_the_glide():
    mode, w = make(analog_cfg(smooth_seconds=True))
    mode.tick(at(3, 0, 10))
    mode.tick(at(3, 0, 10))
    assert len(w.ctl("second").named("setAnimations")) == 1


def test_smooth_glide_takes_the_shorter_way_round():
    mode, w = make(analog_cfg(smooth_seconds=True))
    mode.tick(at(0, 59, 58, 666667))          # glides to 59.666667 s = clockwise 358 deg -> Kodi 2.0
    mode.tick(at(1, 0, 0))                    # starts at 2.0, ends at clockwise 6 deg -> Kodi 354.0, via 0
    assert w.ctl("second").named("setAnimations")[-1] == (anim(2.0, -6.0, 1000),)


def test_smooth_mode_leaves_hour_and_minute_hands_at_the_current_time():
    mode, w = make(analog_cfg(smooth_seconds=True))
    mode.tick(at(3, 0, 0))
    mode.tick(at(3, 0, 1))
    assert w.ctl("minute").named("setAnimations")[-1] == (anim(359.9, 359.9),)


def test_smooth_without_show_seconds_has_no_second_hand():
    mode, w = make(analog_cfg(smooth_seconds=True, show_seconds=False))
    mode.tick(at(3, 0, 0))
    assert w.ctl("second").named("setAnimations") == []


def test_non_smooth_second_hand_never_glides():
    mode, w = make()
    for s in range(5):
        mode.tick(at(3, 0, s))
    for (anims,) in w.ctl("second").named("setAnimations"):
        assert anims[0][1].endswith("time=0 condition=true")


def test_tick_refreshes_the_date_label_only_when_it_changes():
    mode, w = make()
    mode.tick(datetime(2026, 11, 13, 23, 59, 58))
    mode.tick(datetime(2026, 11, 13, 23, 59, 59))
    assert w.ctl("date").named("setLabel") == [("Friday, 13 November",)]
    mode.tick(datetime(2026, 11, 14, 0, 0, 0))
    assert w.ctl("date").named("setLabel")[-1] == ("Saturday, 14 November",)
    assert len(w.ctl("date").named("setLabel")) == 2


def test_date_label_untouched_when_show_date_is_off():
    mode, w = make(analog_cfg(show_date=False))
    mode.tick(at(3, 0, 0))
    assert w.ctl("date").named("setLabel") == []


def test_a_failing_control_does_not_stop_the_others_and_is_retried(monkeypatch):
    monkeypatch.setattr(modes_analog.log, "error", lambda *a: None)
    w = FakeWindow(hour=("setAnimations",))
    mode, _ = make(window=w)
    mode.tick(at(3, 0, 0))
    assert len(w.ctl("minute").named("setAnimations")) == 1
    assert len(w.ctl("second").named("setAnimations")) == 1
    w.ctl("hour").fail.clear()
    mode.tick(at(3, 0, 0))
    assert w.ctl("hour").named("setAnimations") == [(anim(270.0, 270.0),)]   # retried
    assert len(w.ctl("minute").named("setAnimations")) == 1                    # not repeated


def test_a_failing_control_in_apply_does_not_stop_the_others(monkeypatch):
    monkeypatch.setattr(modes_analog.log, "error", lambda *a: None)
    w = FakeWindow(dial=("setImage",))
    make(window=w)
    assert w.ctl("hour").named("setImage") and w.ctl("cap").named("setColorDiffuse")


def test_a_failing_control_logs_once_per_key_until_it_succeeds(monkeypatch):
    errors = []
    monkeypatch.setattr(modes_analog.log, "error", lambda *a: errors.append(a))
    w = FakeWindow(second=("setAnimations",))
    mode, _ = make(window=w)
    for second in range(5):                                         # the tick retries the failing hand every second
        mode.tick(at(3, 0, second))
    assert len([e for e in errors if e[1] == "second hand"]) == 1
    w.ctl("second").fail.clear()                                     # it works again ...
    mode.tick(at(3, 0, 5))
    assert len(w.ctl("second").named("setAnimations")) == 1
    w.ctl("second").fail.add("setAnimations")                        # ... and fails again: one new line
    for second in range(6, 10):
        mode.tick(at(3, 0, second))
    assert len([e for e in errors if e[1] == "second hand"]) == 2


def test_failures_of_different_controls_each_log_once(monkeypatch):
    errors = []
    monkeypatch.setattr(modes_analog.log, "error", lambda *a: errors.append(a))
    w = FakeWindow(second=("setAnimations",), dial=("setImage",))
    mode, _ = make(window=w)                                         # the dial texture fails in apply()
    for second in range(3):
        mode.tick(at(3, 0, second))
    keys = sorted(e[1] for e in errors)
    assert keys.count("second hand") == 1 and keys.count("dial texture") == 1
    mode.apply(analog_cfg())                                         # a second failing apply() adds no new line
    assert sorted(e[1] for e in errors).count("dial texture") == 1


def test_a_failing_date_label_logs_once(monkeypatch):
    errors = []
    monkeypatch.setattr(modes_analog.log, "error", lambda *a: errors.append(a))
    w = FakeWindow(date=("setLabel",))
    mode, _ = make(analog_cfg(show_date=True), window=w)
    for second in range(4):
        mode.tick(at(3, 0, second))
    assert len([e for e in errors if e[1] == "date label"]) == 1

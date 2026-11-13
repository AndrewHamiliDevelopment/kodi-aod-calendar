"""AutoOpener: when the service launches the AOD window by itself."""
from __future__ import annotations

from datetime import timedelta

from resources.lib.aod.auto_open import AutoOpener
from tests.helpers import T


class Rig:
    def __init__(self, setting=10, idle=600.0, playing=False, window_open=False):
        self.setting = setting
        self.idle = idle
        self.playing = playing
        self.window_open = window_open
        self.now = T(2026, 11, 16, 6, 0, 0)
        self.calls = []
        self.opened = 0
        self.fail = set()

    def _maybe_fail(self, name):
        self.calls.append(name)
        if name in self.fail:
            raise RuntimeError(name + " broke")

    def read_setting(self):
        self._maybe_fail("setting")
        return self.setting

    def idle_seconds(self):
        self._maybe_fail("idle")
        return self.idle

    def is_playing(self):
        self._maybe_fail("playing")
        return self.playing

    def is_open(self):
        self._maybe_fail("open")
        return self.window_open

    def open_window(self):
        self._maybe_fail("launch")
        self.opened += 1

    def clock(self):
        return self.now

    def opener(self):
        return AutoOpener(read_setting=self.read_setting, idle_seconds=self.idle_seconds,
                          is_playing=self.is_playing, window_open=self.is_open,
                          open_window=self.open_window, now=self.clock)


def test_setting_zero_short_circuits_without_touching_other_ports():
    r = Rig(setting=0)
    assert r.opener().tick() is False
    assert r.calls == ["setting"]


def test_negative_setting_is_treated_as_off():
    r = Rig(setting=-5)
    assert r.opener().tick() is False
    assert r.calls == ["setting"]


def test_below_the_idle_threshold_does_not_check_playback_or_window():
    r = Rig(setting=10, idle=599.9)
    assert r.opener().tick() is False
    assert r.calls == ["setting", "idle"]


def test_launches_at_the_idle_threshold():
    r = Rig(setting=10, idle=600.0)
    assert r.opener().tick() is True
    assert r.opened == 1


def test_playing_blocks():
    r = Rig(playing=True)
    assert r.opener().tick() is False
    assert r.opened == 0


def test_already_open_blocks():
    r = Rig(window_open=True)
    assert r.opener().tick() is False
    assert r.opened == 0


def test_cooldown_after_a_launch_is_30_seconds():
    r = Rig()
    o = r.opener()
    assert o.tick() is True
    r.now += timedelta(seconds=29)
    assert o.tick() is False
    assert r.opened == 1
    r.now += timedelta(seconds=1)  # 30 s after the launch
    assert o.tick() is True
    assert r.opened == 2


def test_clock_stepping_back_does_not_wedge_the_cooldown():
    r = Rig()
    o = r.opener()
    assert o.tick() is True
    r.now -= timedelta(hours=1)
    assert o.tick() is True


def test_no_cooldown_when_nothing_was_launched():
    r = Rig(playing=True)
    o = r.opener()
    o.tick()
    r.playing = False
    assert o.tick() is True


def test_a_failing_launch_is_swallowed_and_does_not_start_a_cooldown():
    r = Rig()
    r.fail.add("launch")
    o = r.opener()
    assert o.tick() is False
    r.fail.clear()
    assert o.tick() is True


def test_raising_ports_never_propagate():
    for port in ("setting", "idle", "playing", "open"):
        r = Rig()
        r.fail.add(port)
        assert r.opener().tick() is False
        assert r.opened == 0

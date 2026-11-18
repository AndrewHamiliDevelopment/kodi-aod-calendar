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


# --- AOD during music (Task 24b) -------------------------------------------------------------------------

from resources.lib.aod.music_settings import MusicSettings  # noqa: E402


class MusicRig(Rig):
    def __init__(self, kind=None, flag=True, **kw):
        super().__init__(playing=kind is not None, **kw)
        self.kind = kind
        self.flag = flag

    def read_music(self):
        self.calls.append("music")
        return MusicSettings(aod_during_music=self.flag)

    def playing_kind(self):
        self.calls.append("kind")
        return self.kind

    def opener(self):
        return AutoOpener(read_setting=self.read_setting, idle_seconds=self.idle_seconds,
                          is_playing=self.is_playing, window_open=self.is_open,
                          open_window=self.open_window, now=self.clock,
                          read_music=self.read_music, playing_kind=self.playing_kind)


def test_audio_with_the_flag_on_opens():
    r = MusicRig(kind="audio", flag=True)
    assert r.opener().tick() is True and r.opened == 1


def test_audio_with_the_flag_off_does_not_open_and_asks_is_playing_as_before():
    r = MusicRig(kind="audio", flag=False)
    assert r.opener().tick() is False
    assert "playing" in r.calls and "kind" not in r.calls


def test_video_with_the_flag_on_does_not_open():
    r = MusicRig(kind="video", flag=True)
    assert r.opener().tick() is False and r.opened == 0


def test_flag_on_and_nothing_playing_opens():
    r = MusicRig(kind=None, flag=True)
    assert r.opener().tick() is True


def test_flag_on_makes_one_player_read_and_it_is_the_kind():
    r = MusicRig(kind="audio", flag=True)
    r.opener().tick()
    assert r.calls.count("kind") == 1 and "playing" not in r.calls


def test_the_music_settings_are_read_only_after_the_idle_check():
    r = MusicRig(kind="audio", idle=10.0)
    assert r.opener().tick() is False
    assert "music" not in r.calls


def test_a_failing_music_reader_acts_like_the_flag_off():
    r = MusicRig(kind="audio", flag=True)

    def boom():
        raise RuntimeError("x")

    o = r.opener()
    o._read_music = boom
    assert o.tick() is False and r.opened == 0
    r.kind, r.playing = None, False
    assert o.tick() is True


def test_without_the_music_ports_the_opener_is_unchanged():
    r = Rig(playing=True)
    assert r.opener().tick() is False


# --- RingingOpener: retry opening the AOD while an alarm rings ----------------------------------------------

import pytest  # noqa: E402

from resources.lib.aod import auto_open  # noqa: E402
from resources.lib.aod.auto_open import RingingOpener  # noqa: E402


class RingRig:
    def __init__(self, ringing=True, window_open=False, **kw):
        self.ringing = ringing
        self.window_open = window_open
        self.now = T(2026, 11, 16, 6, 0, 0)
        self.opened = 0
        self.fail = set()
        self.logs = []
        self.opener = RingingOpener(read_ringing=self._read, window_open=self._open, open_window=self._launch,
                                    now=lambda: self.now, **kw)

    def _read(self):
        if "read" in self.fail:
            raise RuntimeError("read broke")
        return {"label": "x"} if self.ringing else None

    def _open(self):
        if "open" in self.fail:
            raise RuntimeError("open broke")
        return self.window_open

    def _launch(self):
        if "launch" in self.fail:
            raise RuntimeError("launch broke")
        self.opened += 1

    def tick(self, seconds=0):
        self.now = self.now + timedelta(seconds=seconds)
        return self.opener.tick()


@pytest.fixture
def logs(monkeypatch):
    seen = []
    monkeypatch.setattr(auto_open.log, "info", lambda *a: seen.append(("info",) + a))
    monkeypatch.setattr(auto_open.log, "warning", lambda *a: seen.append(("warning",) + a))
    monkeypatch.setattr(auto_open.log, "error", lambda *a: seen.append(("error",) + a))
    return seen


def test_the_first_sight_of_the_ring_waits_one_interval_before_retrying(logs):
    r = RingRig()
    assert r.tick() is False and r.opened == 0          # show_ringing made the first attempt this second
    assert r.tick(1) is False and r.opened == 0
    assert r.tick(1) is True and r.opened == 1          # two seconds after first sight
    assert logs == [("info", "retrying to open the AOD for the ringing alarm (attempt %d)", 1)]


def test_it_retries_once_per_interval_while_the_window_stays_closed():
    r = RingRig()
    r.tick()
    results = [r.tick(1) for _ in range(6)]
    assert results == [False, True, False, True, False, True] and r.opened == 3


def test_no_retry_when_the_window_is_open():
    r = RingRig(window_open=True)
    for _ in range(10):
        assert r.tick(1) is False
    assert r.opened == 0


def test_no_retry_when_not_ringing_and_the_window_is_not_even_asked():
    r = RingRig(ringing=False)
    asked = []
    r.opener._window_open = lambda: asked.append(1)
    for _ in range(10):
        assert r.tick(1) is False
    assert r.opened == 0 and asked == []


def test_it_stops_at_max_attempts_with_one_warning(logs):
    r = RingRig(max_attempts=3)
    r.tick()
    for _ in range(30):
        r.tick(2)
    assert r.opened == 3
    assert [entry for entry in logs if entry[0] == "warning"] == [
        ("warning", "giving up opening the AOD for the ringing alarm after %d retries", 3)]


def test_the_counter_resets_when_ringing_ends_so_a_new_ring_starts_fresh(logs):
    r = RingRig(max_attempts=2)
    r.tick()
    for _ in range(6):
        r.tick(2)
    assert r.opened == 2
    r.ringing = False
    r.tick(1)
    r.ringing = True
    assert r.tick(1) is False                           # first sight of the new ring: wait
    assert r.tick(2) is True and r.tick(2) is True and r.tick(2) is False
    assert r.opened == 4
    assert len([e for e in logs if e[0] == "warning"]) == 2   # one warning per ring


def test_the_counter_resets_when_the_window_is_seen_open():
    r = RingRig(max_attempts=2)
    r.tick()
    r.tick(2)
    r.tick(2)
    r.window_open = True
    r.tick(2)
    r.window_open = False                               # closed again while still ringing
    assert r.tick(1) is False                           # waits an interval again
    assert r.tick(2) is True and r.opened == 3


def test_a_clock_stepped_back_does_not_wedge_it():
    r = RingRig()
    r.tick()
    r.tick(-3600)
    assert r.tick(2) is True


@pytest.mark.parametrize("what", ["read", "open", "launch"])
def test_a_failing_port_never_raises_out_of_tick(logs, what):
    r = RingRig()
    r.tick()
    r.fail = {what}
    for _ in range(4):
        r.tick(2)                                       # must not raise
    assert any(entry[0] == "error" for entry in logs)


def test_a_failed_launch_still_counts_as_an_attempt():
    r = RingRig(max_attempts=2)
    r.fail = {"launch"}
    r.tick()
    for _ in range(10):
        r.tick(2)
    r.fail = set()
    assert r.opened == 0 and r.tick(2) is False         # the budget is spent


def test_it_uses_the_defaults_two_seconds_and_fifteen_attempts():
    r = RingRig()
    r.tick()
    assert r.tick(1.9) is False and r.tick(0.1) is True
    for _ in range(40):
        r.tick(2)
    assert r.opened == 15

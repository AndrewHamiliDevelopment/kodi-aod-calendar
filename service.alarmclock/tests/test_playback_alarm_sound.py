from __future__ import annotations

from resources.lib.playback import (
    QUICK_END_LIMIT, QUICK_END_SECONDS, SFX_REPEAT_SECONDS, Playback, VolumeRamp,
)
from tests.fakes import FakeKodi

RAMP = VolumeRamp(20, 80, 60)


def make(**kodi_kw):
    """A FakeKodi, a Playback driven by a hand-cranked clock, and the clock list."""
    k = FakeKodi(**kodi_kw)
    t = [0.0]
    p = Playback(k, clock=lambda: t[0])
    return k, p, t


def take_over(p, **kw):
    args = dict(reason="scheduled", sound_path="s.wav", fallback_path="d.wav", ramp=RAMP,
                override_mute=False)
    args.update(kw)
    return p.take_over(**args)


def names(k, name):
    return [c for c in k.calls if c[0] == name]


def test_constants():
    assert SFX_REPEAT_SECONDS == 10.5
    assert QUICK_END_SECONDS == 2.0
    assert QUICK_END_LIMIT == 3


def test_ramp_is_linear_and_stops():
    k, p, t = make()
    take_over(p, ramp=VolumeRamp(20, 80, 60))
    assert k.volume == 20
    t[0] = 30
    p.tick()
    assert k.volume == 50
    t[0] = 60
    p.tick()
    assert k.volume == 80
    n = len(k.calls)
    t[0] = 90
    p.tick()
    assert len(k.calls) == n  # no more SetVolume


def test_ramp_makes_no_call_when_value_unchanged():
    k, p, t = make()
    take_over(p, ramp=VolumeRamp(20, 80, 60))
    t[0] = 30
    p.tick()
    n = len(k.calls)
    p.tick()  # same clock, same value
    assert len(k.calls) == n


def test_zero_ramp_sets_end_volume_immediately():
    k, p, t = make()
    take_over(p, ramp=VolumeRamp(20, 80, 0))
    assert k.volume == 80
    n = len(k.calls)
    t[0] = 10
    p.tick()
    assert len(k.calls) == n


def test_override_mute_unmutes_and_restore_resets():
    k, p, t = make(volume=40, muted=True)
    snap = p.snapshot()
    take_over(p, override_mute=True)
    assert not k.muted
    p.stop_alarm_sound(reason="scheduled")
    p.restore(snap, reason="scheduled", resume_media=False, restore_volume=True,
              restore_mute=True)
    assert k.muted and k.volume == 40


def test_mute_untouched_when_override_off():
    k, p, t = make(muted=True)
    take_over(p, override_mute=False)
    assert k.muted
    assert not names(k, "Application.SetMute")


def test_loops_on_ended_without_touching_repeat():
    k, p, t = make()
    take_over(p)
    k.fire_ended()
    assert [c for c in k.calls if c[0] == "play_file"].count(("play_file", "s.wav")) == 2
    assert not any("Repeat" in str(c) for c in k.calls)


def test_ended_without_active_alarm_does_nothing():
    k, p, t = make()
    k.fire_ended()
    assert k.calls == []


def test_tight_replay_guard_advances_fallback():
    k, p, t = make()
    take_over(p)
    t[0] += 0.1
    for _ in range(QUICK_END_LIMIT + 3):
        k.fire_ended()  # sound "ends" instantly each time
    assert len(names(k, "play_file")) <= 1 + QUICK_END_LIMIT + 1  # bounded, then sfx
    assert any(c[0] == "play_sfx" for c in k.calls)


def test_slow_endings_keep_looping_and_reset_the_counter():
    k, p, t = make()
    take_over(p)
    for _ in range(QUICK_END_LIMIT * 3):
        t[0] += QUICK_END_SECONDS + 1  # the sound played properly before it ended
        k.fire_ended()
    assert names(k, "play_file") == [("play_file", "s.wav")] * (1 + QUICK_END_LIMIT * 3)
    assert not names(k, "play_sfx")


def test_slow_ending_resets_quick_counter():
    k, p, t = make()
    take_over(p)
    t[0] += 0.1
    for _ in range(QUICK_END_LIMIT - 1):
        k.fire_ended()  # two quick endings, still on custom
    t[0] += QUICK_END_SECONDS + 1
    k.fire_ended()  # slow: counter back to 0
    t[0] += 0.1
    for _ in range(QUICK_END_LIMIT - 1):
        k.fire_ended()  # two more quick endings: still not advanced
    assert ("play_file", "d.wav") not in k.calls
    assert not names(k, "play_sfx")


def test_failed_replay_advances_stage_immediately():
    k, p, t = make()
    take_over(p)
    k.fail_play = {"s.wav"}
    t[0] += 5
    k.fire_ended()
    assert ("play_file", "d.wav") in k.calls and k.now_playing["file"] == "d.wav"
    k.fail_play = {"s.wav", "d.wav"}
    t[0] += 5
    k.fire_ended()
    assert ("play_sfx", "d.wav") in k.calls


def test_ended_in_sfx_stage_does_nothing():
    k, p, t = make()
    k.fail_play = {"s.wav", "d.wav"}
    take_over(p)
    n = len(k.calls)
    k.fire_ended()
    assert len(k.calls) == n


def test_fallback_chain_custom_then_default_then_sfx():
    k, p, t = make()
    k.fail_play = {"s.wav"}
    assert take_over(p)
    assert k.now_playing["file"] == "d.wav"
    k2, p2, t2 = make()
    k2.fail_play = {"s.wav", "d.wav"}
    assert take_over(p2)
    assert ("play_sfx", "d.wav") in k2.calls
    t2[0] += 11
    p2.tick()
    assert len(names(k2, "play_sfx")) == 2  # repeated by timer


def test_sfx_timer_waits_for_repeat_interval():
    k, p, t = make()
    k.fail_play = {"s.wav", "d.wav"}
    take_over(p)
    t[0] += SFX_REPEAT_SECONDS - 0.1
    p.tick()
    assert len(names(k, "play_sfx")) == 1
    t[0] += 0.1
    p.tick()
    assert len(names(k, "play_sfx")) == 2


def test_everything_fails_returns_false():
    k, p, t = make()
    k.fail_play = {"s.wav", "d.wav"}
    k.fail_sfx = True
    assert take_over(p) is False
    n = len(k.calls)
    t[0] += 100
    p.tick()
    k.fire_ended()
    assert len(k.calls) == n  # nothing is active afterwards


def test_sfx_failing_on_later_tick_does_not_crash_or_hammer():
    k, p, t = make()
    k.fail_play = {"s.wav", "d.wav"}
    assert take_over(p)
    k.fail_sfx = True
    t[0] += SFX_REPEAT_SECONDS
    p.tick()  # raises inside the port; must be swallowed
    assert len(names(k, "play_sfx")) == 2
    t[0] += 1
    p.tick()
    p.tick()
    assert len(names(k, "play_sfx")) == 2  # not retried before the next interval
    t[0] += SFX_REPEAT_SECONDS
    p.tick()
    assert len(names(k, "play_sfx")) == 3


def test_stop_cancels_loop_and_ramp():
    k, p, t = make()
    take_over(p)
    p.stop_alarm_sound(reason="scheduled")
    n = len(k.calls)
    k.fire_ended()
    t[0] += 100
    p.tick()
    assert len(k.calls) == n


def test_stop_sfx_only_called_after_sfx_stage():
    k, p, t = make()
    take_over(p)
    p.stop_alarm_sound(reason="scheduled")
    assert not names(k, "stop_sfx")

    k2, p2, t2 = make()
    k2.fail_play = {"s.wav", "d.wav"}
    take_over(p2)
    p2.stop_alarm_sound(reason="scheduled")
    assert names(k2, "stop_sfx") == [("stop_sfx",)]
    n = len(k2.calls)
    t2[0] += 100
    p2.tick()
    assert len(k2.calls) == n


def test_new_take_over_resets_previous_state():
    k, p, t = make()
    k.fail_play = {"s.wav", "d.wav"}
    take_over(p)  # sfx stage
    k.fail_play = set()
    t[0] += 1
    assert take_over(p)
    assert names(k, "stop_sfx")  # the old sfx was silenced
    k.fire_ended()
    assert names(k, "play_file")[-1] == ("play_file", "s.wav")  # back on the custom stage

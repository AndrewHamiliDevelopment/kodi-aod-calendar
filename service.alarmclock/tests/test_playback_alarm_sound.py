from __future__ import annotations

from resources.lib import log

from resources.lib.playback import (
    QUICK_END_LIMIT, QUICK_END_SECONDS, RATE_MAX_RESTARTS, RATE_MIN_AVERAGE_SECONDS, SFX_REPEAT_SECONDS, STALE_EVENT_SECONDS, Playback,
    VolumeRamp,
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
    assert QUICK_END_SECONDS == 0.3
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
    t[0] += 5  # past the stale-event window of the failed starts
    assert take_over(p)
    assert names(k, "stop_sfx")  # the old sfx was silenced
    k.fire_ended()
    assert names(k, "play_file")[-1] == ("play_file", "s.wav")  # back on the custom stage


def first_index(k, name):
    return next(i for i, c in enumerate(k.calls) if c[0] == name)


def call_index(k, name, params):
    return next(i for i, c in enumerate(k.calls) if c[0] == name and c[1] == params)


def test_volume_and_mute_are_set_before_the_sound_starts():
    k, p, t = make(volume=100, muted=True)
    assert take_over(p, override_mute=True)
    play = first_index(k, "play_file")
    assert call_index(k, "Application.SetVolume", {"volume": RAMP.start}) < play
    assert call_index(k, "Application.SetMute", {"mute": False}) < play
    assert k.volume == RAMP.start and not k.muted


def test_zero_ramp_sets_end_volume_before_the_sound_starts():
    k, p, t = make(volume=100)
    assert take_over(p, ramp=VolumeRamp(20, 80, 0))
    assert call_index(k, "Application.SetVolume", {"volume": 80}) < first_index(k, "play_file")
    assert not names(k, "Application.SetVolume")[1:]  # only the one call


def test_volume_set_before_sfx_stage_too():
    k, p, t = make(volume=100)
    k.fail_play = {"s.wav", "d.wav"}
    assert take_over(p)
    assert call_index(k, "Application.SetVolume", {"volume": RAMP.start}) < first_index(k, "play_sfx")


def test_total_failure_puts_volume_and_mute_back():
    k, p, t = make(volume=33, muted=True, fail_sfx=True)
    k.fail_play = {"s.wav", "d.wav"}
    assert take_over(p, override_mute=True) is False
    assert k.volume == 33 and k.muted
    assert names(k, "Application.SetVolume")[-1] == ("Application.SetVolume", {"volume": 33})
    assert names(k, "Application.SetMute")[-1] == ("Application.SetMute", {"mute": True})


def test_total_failure_issues_no_revert_for_unchanged_values():
    k, p, t = make(volume=RAMP.start, muted=False, fail_sfx=True)
    k.fail_play = {"s.wav", "d.wav"}
    assert take_over(p, override_mute=True) is False
    assert len(names(k, "Application.SetVolume")) == 1  # only the forward call
    assert len(names(k, "Application.SetMute")) == 1


def test_total_failure_without_mute_override_leaves_mute_alone():
    k, p, t = make(volume=33, muted=True, fail_sfx=True)
    k.fail_play = {"s.wav", "d.wav"}
    assert take_over(p) is False
    assert not names(k, "Application.SetMute")
    assert k.muted and k.volume == 33


def plays(k):
    return len(names(k, "play_file"))


def test_stale_error_after_failed_start_is_ignored_once():
    k, p, t = make()
    k.fail_play = {"s.wav"}
    assert take_over(p)  # custom failed, default plays
    n = plays(k)
    t[0] += 1
    k.fire_ended()  # the failed custom start's error event
    assert plays(k) == n and p._quick_ends == 0
    k.fire_ended()  # the budget was one: a real ending now
    assert plays(k) == n + 1 and names(k, "play_file")[-1] == ("play_file", "d.wav")
    assert p._quick_ends == 0  # a natural end after a second of playing is no failure


def test_stale_budget_expires_after_window():
    k, p, t = make()
    k.fail_play = {"s.wav"}
    assert take_over(p)
    n = plays(k)
    t[0] += STALE_EVENT_SECONDS + 0.5
    k.fire_ended()
    assert plays(k) == n + 1


def test_two_failed_starts_ignore_two_early_events():
    k, p, t = make()
    k.fail_play = {"s.wav"}
    assert take_over(p)
    assert take_over(p)  # a second alarm start, custom fails again
    n = plays(k)
    k.fire_ended()
    k.fire_ended()
    assert plays(k) == n
    k.fire_ended()
    assert plays(k) == n + 1


def test_failed_replay_start_also_counts_as_stale_budget():
    k, p, t = make()
    take_over(p)
    k.fail_play = {"s.wav"}
    t[0] += 5
    k.fire_ended()  # replay: custom fails, default plays
    n = plays(k)
    t[0] += 1
    k.fire_ended()  # stale error for the failed replay
    assert plays(k) == n
    k.fire_ended()
    assert plays(k) == n + 1


# --- a short custom sound that ends naturally keeps looping (final review R1 I2) --------------------------

def test_a_short_custom_sound_ending_naturally_loops_forever_and_is_never_replaced():
    k, p, t = make()
    take_over(p)
    for _ in range(10):  # a 1.5 s beep: it ends, well past the quick-failure window, ten times
        t[0] += 1.5
        k.fire_ended()
    assert names(k, "play_file") == [("play_file", "s.wav")] * 11
    assert not names(k, "play_sfx") and p._stage == "custom"


def test_real_errors_still_fall_back_to_the_default_after_the_limit():
    k, p, t = make()
    take_over(p)
    for _ in range(QUICK_END_LIMIT):
        t[0] += 5  # each errored long after its start: still an error
        k.fire_ended(error=True)
    assert names(k, "play_file")[-1] == ("play_file", "d.wav")
    assert p._stage == "default"


def test_errors_are_counted_in_a_row_a_natural_end_resets_them():
    k, p, t = make()
    take_over(p)
    for _ in range(QUICK_END_LIMIT - 1):
        t[0] += 5
        k.fire_ended(error=True)
    t[0] += 1.5
    k.fire_ended()                      # a natural end: the counter starts over
    for _ in range(QUICK_END_LIMIT - 1):
        t[0] += 5
        k.fire_ended(error=True)
    assert ("play_file", "d.wav") not in k.calls


def test_immediate_endings_still_count_as_failures_without_an_error_flag():
    k, p, t = make()
    take_over(p)
    for _ in range(QUICK_END_LIMIT):
        t[0] += QUICK_END_SECONDS / 2   # the "natural" end came at once: nothing real plays
        k.fire_ended()
    assert p._stage == "default" and names(k, "play_file")[-1] == ("play_file", "d.wav")


def test_an_end_just_past_the_quick_window_is_natural():
    k, p, t = make()
    take_over(p)
    for _ in range(QUICK_END_LIMIT * 2):
        t[0] += QUICK_END_SECONDS + 0.05
        k.fire_ended()
    assert p._stage == "custom" and p._quick_ends == 0


# --- the sfx fallback never mixes into the user's own media (final review R1 m6) ----------------------------

USER_MEDIA = dict(type="video", file="/m/user.mkv", position_s=1.0, paused=False,
                  playlist_id=None, playlist_position=None)


def sfx_stage():
    k, p, t = make()
    k.fail_play = {"s.wav", "d.wav"}
    assert take_over(p)
    assert len(names(k, "play_sfx")) == 1
    return k, p, t


def test_sfx_is_repeated_while_nothing_else_plays():
    k, p, t = sfx_stage()
    t[0] += SFX_REPEAT_SECONDS
    p.tick()
    assert len(names(k, "play_sfx")) == 2


def test_sfx_repeat_is_not_started_while_user_media_plays_and_the_stage_ends(monkeypatch):
    warnings = []
    monkeypatch.setattr("resources.lib.playback.log.warning", lambda msg, *a: warnings.append(msg))
    k, p, t = sfx_stage()
    k.start_playing(USER_MEDIA)                # the user starts something during the fallback stage
    t[0] += SFX_REPEAT_SECONDS
    p.tick()
    assert len(names(k, "play_sfx")) == 1
    assert names(k, "stop_sfx")
    assert any("other media" in w for w in warnings)
    n = len(k.calls)
    t[0] += 100
    p.tick()
    assert len(k.calls) == n                   # the sound stage is over: no more ramp or sfx calls
    assert k.now_playing["file"] == "/m/user.mkv"   # and the user's media was not touched


def stuck_player(k, path):
    k.start_playing(dict(type="audio", file=path, position_s=0.0, paused=False, playlist_id=None, playlist_position=None))


def test_a_stuck_player_holding_the_alarm_sound_does_not_end_the_sfx():
    for path in ("s.wav", "d.wav", "./s.wav"):
        k, p, t = sfx_stage()
        stuck_player(k, path)                  # left behind by the failed sound start: it is the alarm's own file
        t[0] += SFX_REPEAT_SECONDS
        p.tick()
        assert len(names(k, "play_sfx")) == 2, path
        assert not names(k, "stop_sfx"), path


def test_a_player_with_other_media_still_ends_the_sfx_even_next_to_the_alarm_files():
    k, p, t = sfx_stage()
    stuck_player(k, "/m/user.mp3")
    t[0] += SFX_REPEAT_SECONDS
    p.tick()
    assert len(names(k, "play_sfx")) == 1 and names(k, "stop_sfx")


def test_a_player_whose_file_cannot_be_read_counts_as_other_media():
    k, p, t = sfx_stage()
    stuck_player(k, "s.wav")
    k.fail_rpc.add("Player.GetItem")
    t[0] += SFX_REPEAT_SECONDS
    p.tick()
    assert len(names(k, "play_sfx")) == 1 and names(k, "stop_sfx")


def test_a_failing_player_read_keeps_the_sfx_going():
    k, p, t = sfx_stage()
    k.fail_rpc.add("Player.GetActivePlayers")
    t[0] += SFX_REPEAT_SECONDS
    p.tick()
    assert len(names(k, "play_sfx")) == 2


# --- the restart-rate guard: a sound that ends just past the quick window, again and again -------------------------

def warnings_of(monkeypatch):
    lines = []
    monkeypatch.setattr(log, "warning", lambda msg, *args: lines.append(msg % args if args else msg))
    return lines


def test_rate_guard_constants():
    assert RATE_MAX_RESTARTS == 20 and RATE_MIN_AVERAGE_SECONDS == 1.0


def test_a_sound_that_ends_after_a_third_of_a_second_forever_falls_back_to_the_default(monkeypatch):
    lines = warnings_of(monkeypatch)
    k, p, t = make()
    take_over(p)
    for _ in range(RATE_MAX_RESTARTS):                 # 0.4 s each: past QUICK_END_SECONDS, so never a "quick end"
        t[0] += 0.4
        k.fire_ended()
    assert p._stage == "custom" and not names(k, "play_sfx")      # 20 restarts are still allowed
    t[0] += 0.4
    k.fire_ended()                                      # the 21st within 60 s, average 0.4 s
    assert p._stage == "default" and names(k, "play_file")[-1] == ("play_file", "d.wav")
    assert len([m for m in lines if "restarted" in m]) == 1
    assert p._quick_ends < QUICK_END_LIMIT                # it was the rate guard, not the quick-end counter


def test_the_guard_falls_back_one_stage_at_a_time_down_to_the_sfx(monkeypatch):
    lines = warnings_of(monkeypatch)
    k, p, t = make()
    take_over(p)
    for _ in range(RATE_MAX_RESTARTS + 1):
        t[0] += 0.4
        k.fire_ended()
    assert p._stage == "default"
    for _ in range(RATE_MAX_RESTARTS):
        t[0] += 0.4
        k.fire_ended()
    assert p._stage == "default"                          # the history restarted with the new stage
    t[0] += 0.4
    k.fire_ended()
    assert p._stage == "sfx" and names(k, "play_sfx")
    assert len([m for m in lines if "restarted" in m]) == 2


def test_a_legitimately_short_sound_looping_every_one_and_a_half_seconds_is_never_replaced(monkeypatch):
    lines = warnings_of(monkeypatch)
    k, p, t = make()
    take_over(p)
    for _ in range(90):                                   # a 1.5 s beep for 135 s: about 40 restarts a minute
        t[0] += 1.5
        k.fire_ended()
    assert p._stage == "custom" and not names(k, "play_sfx")
    assert names(k, "play_file") == [("play_file", "s.wav")] * 91
    assert not [m for m in lines if "restarted" in m]


def test_endings_older_than_a_minute_do_not_count(monkeypatch):
    warnings_of(monkeypatch)
    k, p, t = make()
    take_over(p)
    for _ in range(15):
        t[0] += 0.4
        k.fire_ended()
    t[0] += 70.0                                          # a long pause: the first fifteen leave the 60 s window
    k.fire_ended()
    for _ in range(14):
        t[0] += 0.4
        k.fire_ended()
    assert p._stage == "custom"                           # 15 in the window, not more than 20


def test_the_average_decides_not_a_single_short_ending(monkeypatch):
    warnings_of(monkeypatch)
    k, p, t = make()
    take_over(p)
    for i in range(RATE_MAX_RESTARTS + 5):                # mostly long plays with an occasional short one: average > 1 s
        t[0] += 0.4 if i % 5 == 0 else 2.0
        k.fire_ended()
    assert p._stage == "custom"

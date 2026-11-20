from __future__ import annotations

from datetime import datetime, timedelta
from unittest.mock import MagicMock

import pytest

from resources.lib.engine import AlarmEngine
from resources.lib.playback import Playback, Snapshot
from tests.fakes import FakeKodi
from tests.helpers import T, make_alarm, make_cfg

VIDEO = dict(type="video", file="/m/a.mkv", position_s=123.4, paused=True,
             playlist_id=1, playlist_position=2)
OTHER = dict(type="video", file="/m/b.mkv", position_s=5.0, paused=False,
             playlist_id=None, playlist_position=None)
NO_MEDIA = Snapshot(None, None, 0.0, False, None, None, 50, False)


def D(h, m, s=0):
    """A time on Monday 2026-11-16."""
    return T(2026, 11, 16, h, m, s)


class FakeUi:
    def __init__(self):
        self.events = []
        self.fail = set()

    def _record(self, name, *args):
        if name in self.fail:
            raise RuntimeError("ui %s failed" % name)
        self.events.append((name,) + args)

    def show_ringing(self, label, alarm_id):
        self._record("show_ringing", label, alarm_id)

    def wake_screen(self):
        self._record("wake_screen")

    def show_snoozed(self, until):
        self._record("show_snoozed", until)

    def show_idle(self):
        self._record("show_idle")

    def notify(self, message):
        self._record("notify", message)

    @property
    def notifies(self):
        return [e[1] for e in self.events if e[0] == "notify"]

    def events_contain(self, name):
        return any(e[0] == name for e in self.events)


class MemoryStore:
    def __init__(self, value=None):
        self.value = value
        self.saves = []

    def load(self):
        return self.value

    def save(self, when):
        self.value = when
        self.saves.append(when)


class Rig:
    """An engine on a mutable clock, with a real Playback(FakeKodi) unless a playback is given."""

    def __init__(self, playback=None, alarms=None, start=D(6, 0, 0), store=None, volume=50,
                 muted=False, media=VIDEO, mono=None, **playback_cfg):
        self.k = FakeKodi(media, volume=volume, muted=muted)
        self.pb = playback if playback is not None else Playback(self.k)
        self.ui = FakeUi()
        self.store = store if store is not None else MemoryStore()
        self.cfg = make_cfg(alarms if alarms is not None else [make_alarm()], **playback_cfg)
        self.done = []
        self.clock = start
        self.mono = mono  # a steady clock for the engine; None: derived from the wall clock
        self.engine = self.new_engine(now=start)

    def new_engine(self, now=None, resolve_sound=None):
        if now is not None:
            self.clock = now
        return AlarmEngine(
            get_config=lambda: self.cfg, playback=self.pb, ui=self.ui,
            resolve_sound=resolve_sound or (lambda sound: "/s/custom.wav"),
            default_sound_path="/s/default.wav",
            last_tick_store=self.store, on_one_shot_done=self.done.append,
            now=lambda: self.clock, mono=self.mono)

    def tick_at(self, h, m, s=0):
        self.clock = D(h, m, s)
        self.engine.tick()

    def ring(self, at=(6, 30, 0)):
        self.tick_at(*at)
        assert self.engine.status()["state"] == "ringing"

    def refire(self):
        until = datetime.fromisoformat(self.engine.status()["next_fire"])
        self.clock = until
        self.engine.tick()
        assert self.engine.status()["state"] == "ringing"

    def snooze_and_refire(self):
        assert self.engine.snooze()
        self.refire()

    @property
    def state(self):
        return self.engine.status()["state"]

    def restored(self):
        return (self.k.now_playing is not None and self.k.now_playing["file"] == VIDEO["file"]
                and self.k.volume == 50)


def mock_playback():
    pb = MagicMock(spec=Playback)
    pb.snapshot.return_value = NO_MEDIA
    pb.take_over.return_value = True
    return pb


def ring_one_shot(rig):
    rig.cfg["alarms"] = [make_alarm(one_shot_date="2026-11-16")]
    rig.ring()


# --- scheduled fire ------------------------------------------------------------------

def test_scheduled_fire_sequence():
    r = Rig()
    r.tick_at(6, 30, 0)
    assert r.state == "ringing"
    assert r.ui.events[:2] == [("show_ringing", "Weekday wake-up", "a1"), ("wake_screen",)]
    names = [c[0] for c in r.k.mutating_calls]
    assert names[0] == "Player.Stop" and names.index("Application.SetVolume") < names.index("play_file")


def test_take_over_arguments_come_from_alarm_and_config():
    pb = mock_playback()
    r = Rig(playback=pb, override_mute=False)
    r.ring()
    kwargs = pb.take_over.call_args.kwargs
    assert kwargs["sound_path"] == "/s/custom.wav" and kwargs["fallback_path"] == "/s/default.wav"
    assert (kwargs["ramp"].start, kwargs["ramp"].end, kwargs["ramp"].ramp_seconds) == (20, 80, 60)
    assert kwargs["override_mute"] is False


def test_late_fire_beyond_grace_is_skipped():
    r = Rig()
    r.tick_at(5, 0, 0)
    r.tick_at(6, 40, 0)
    assert r.state == "idle" and r.k.mutating_calls == []


def test_late_fire_within_grace_rings():
    r = Rig()
    r.tick_at(5, 0, 0)
    r.tick_at(6, 33, 0)
    assert r.state == "ringing"


def test_scheduled_fire_uses_reason_scheduled():
    pb = mock_playback()
    r = Rig(playback=pb)
    r.ring()
    assert pb.take_over.call_args.kwargs["reason"] == "scheduled"
    r.engine.dismiss()
    assert pb.stop_alarm_sound.call_args.kwargs["reason"] == "scheduled"
    assert pb.restore.call_args.kwargs["reason"] == "scheduled"


def test_tick_always_advances_playback():
    pb = mock_playback()
    r = Rig(playback=pb)
    r.tick_at(6, 1, 0)
    r.tick_at(6, 1, 1)
    assert pb.tick.call_count == 2


def test_second_alarm_due_while_ringing_waits_and_rings_when_the_first_ends():
    pb = mock_playback()
    r = Rig(playback=pb)
    r.ring()
    r.cfg["alarms"].append(make_alarm(id="a2", label="Second", time="06:31"))
    r.tick_at(6, 31, 0)
    assert pb.take_over.call_count == 1
    assert r.engine.status()["alarm_id"] == "a1"
    r.engine.dismiss()
    r.tick_at(6, 31, 1)  # still within the grace period: the pending occurrence rings now, once
    assert r.state == "ringing" and r.engine.status()["alarm_id"] == "a2"
    assert pb.take_over.call_count == 2
    r.engine.dismiss()
    r.tick_at(6, 31, 2)
    assert r.state == "idle"


def test_simultaneous_alarms_ring_one_after_the_other():
    pb = mock_playback()
    r = Rig(playback=pb, alarms=[make_alarm(id="b", label="B"), make_alarm(id="a", label="A")])
    r.ring()
    assert pb.take_over.call_count == 1 and r.engine.status()["alarm_id"] == "a"
    r.engine.dismiss()
    r.tick_at(6, 30, 1)
    assert r.state == "ringing" and r.engine.status()["alarm_id"] == "b"
    r.engine.dismiss()
    r.tick_at(6, 30, 2)
    assert r.state == "idle"


def test_same_occurrence_never_rings_twice():
    r = Rig()
    r.ring(at=(6, 30, 0))
    r.engine.dismiss()
    r.tick_at(6, 29, 58)
    r.tick_at(6, 30, 1)
    assert r.state == "idle"


# --- dismiss -------------------------------------------------------------------------

def test_dismiss_restores_and_idles():
    r = Rig()
    r.ring()
    assert r.engine.dismiss()
    assert r.state == "idle" and r.ui.events[-1] == ("show_idle",)
    assert r.k.now_playing["file"] == "/m/a.mkv"


def test_dismiss_when_not_ringing_returns_false():
    r = Rig()
    assert r.engine.dismiss() is False
    assert r.engine.snooze() is False


def test_dismiss_while_snoozed_cancels_the_alarm_without_any_player_call():
    r = Rig()
    r.ring(at=(6, 30, 10))
    assert r.engine.snooze() and r.state == "snoozed"
    r.k.start_playing(OTHER)                      # the user started something else during the snooze
    r.k.volume = 33
    calls_before = len(r.k.calls)
    assert r.engine.dismiss() is True
    assert r.state == "idle"
    assert r.k.calls[calls_before:] == []         # nothing was stopped, restored or resumed
    assert r.k.now_playing["file"] == OTHER["file"] and r.k.volume == 33
    assert r.ui.events[-1] == ("show_idle",)      # which clears the snooze property
    status = r.engine.status()
    assert status["alarm_id"] is None and status["snoozes_used"] == 0           # the counters are reset
    assert status["next_fire"] == r.engine.next_alarm()[1].isoformat()          # the next alarm, not the old snooze time
    assert r.done == []                                                         # a recurring alarm stays enabled
    r.tick_at(6, 39, 10)                          # the cancelled snooze never comes back
    assert r.state == "idle" and r.engine.dismiss() is False


def test_dismiss_while_snoozed_makes_no_stop_restore_or_take_over_call_on_the_playback():
    pb = mock_playback()
    r = Rig(playback=pb)
    r.ring()
    r.engine.snooze()
    stops, restores, takes = pb.stop_alarm_sound.call_count, pb.restore.call_count, pb.take_over.call_count
    assert r.engine.dismiss()
    assert (pb.stop_alarm_sound.call_count, pb.restore.call_count, pb.take_over.call_count) == (stops, restores, takes)
    assert [c for c in pb.method_calls if c[0] not in ("snapshot", "take_over", "stop_alarm_sound", "restore", "tick")] == []


def test_dismiss_while_snoozed_disables_a_scheduled_one_shot_like_a_dismissed_ring():
    r = Rig()
    ring_one_shot(r)
    r.engine.snooze()
    assert r.done == []
    assert r.engine.dismiss()
    assert r.done == ["a1"] and r.state == "idle"
    assert r.ui.events[-1] == ("show_idle",)


def test_dismiss_while_snoozed_does_not_disable_a_test_rings_one_shot():
    r = Rig()
    r.cfg["alarms"] = [make_alarm(one_shot_date="2026-11-16")]
    assert r.engine.fire_test("a1")
    r.engine.snooze()
    assert r.engine.dismiss()
    assert r.done == [] and r.state == "idle"


def test_dismiss_twice_and_snooze_after_a_snoozed_dismiss_are_refused():
    r = Rig()
    r.ring()
    r.engine.snooze()
    assert r.engine.snooze() is False and r.state == "snoozed"      # a snooze while snoozed is still a no-op
    assert r.engine.dismiss() is True
    assert r.engine.dismiss() is False and r.engine.snooze() is False
    assert r.state == "idle"


def test_a_snoozed_dismiss_after_a_re_ring_cycle_and_a_ringing_dismiss_still_work():
    r = Rig()
    r.ring()
    r.snooze_and_refire()
    assert r.engine.snooze() and r.engine.status()["snoozes_used"] == 2
    assert r.engine.dismiss() and r.state == "idle" and r.engine.status()["snoozes_used"] == 0
    r.cfg["alarms"].append(make_alarm(id="a2", time="06:50"))
    r.tick_at(6, 50, 0)
    assert r.state == "ringing" and r.engine.status()["alarm_id"] == "a2"
    assert r.engine.dismiss() and r.state == "idle"


def test_a_failing_ui_does_not_block_a_snoozed_dismiss():
    r = Rig()
    r.ring()
    r.engine.snooze()
    r.ui.fail = {"show_idle"}
    assert r.engine.dismiss() is True and r.state == "idle"


def test_dismiss_respects_resume_after_alarm_flag():
    r = Rig(resume_after_alarm=False)
    r.ring()
    r.engine.dismiss()
    assert "Player.Open" not in [c[0] for c in r.k.calls]


def test_restore_failure_never_raises_or_notifies_error():
    r = Rig()
    r.k.fail_rpc = {"Player.Open"}
    r.ring()
    assert r.engine.dismiss()
    assert r.state == "idle" and r.ui.notifies == []


def test_failing_ui_does_not_block_dismiss():
    r = Rig()
    r.ring()
    r.ui.fail = {"show_idle"}
    assert r.engine.dismiss() is True
    assert r.state == "idle"


def test_failing_ui_does_not_block_snooze_or_fire():
    r = Rig()
    r.ui.fail = {"show_ringing", "wake_screen", "show_snoozed"}
    r.ring()
    assert r.engine.snooze() is True
    assert r.state == "snoozed"


# --- snooze --------------------------------------------------------------------------

def test_snooze_refires_without_resuming_media():
    r = Rig()
    r.ring(at=(6, 30, 10))
    assert r.engine.snooze() and r.state == "snoozed"
    assert "Player.Open" not in [c[0] for c in r.k.calls]
    r.tick_at(6, 39, 9)
    assert r.state == "snoozed"
    r.tick_at(6, 39, 10)
    assert r.state == "ringing"
    assert r.engine.status()["snoozes_used"] == 1


def test_snooze_beyond_max_acts_as_dismiss():
    r = Rig()
    r.ring()
    for _ in range(3):
        r.snooze_and_refire()
    assert r.engine.snooze()
    assert r.state == "idle"
    assert r.ui.events[-1] == ("show_idle",)


def test_next_alarm_reports_snooze_time():
    r = Rig()
    r.ring(at=(6, 30, 10))
    r.engine.snooze()
    assert r.engine.status()["next_fire"].startswith("2026-11-16T06:39:10")


def test_snooze_shows_snoozed_ui_with_time():
    r = Rig()
    r.ring(at=(6, 30, 10))
    r.engine.snooze()
    assert r.ui.events[-1] == ("show_snoozed", T(2026, 11, 16, 6, 39, 10))


def test_snooze_restores_volume_and_mute_but_not_media():
    r = Rig(volume=40, muted=True)
    r.ring()
    r.engine.snooze()
    assert (r.k.volume, r.k.muted) == (40, True)
    assert "Player.Open" not in [c[0] for c in r.k.calls]


def test_re_ring_recaptures_volume_but_keeps_media_snapshot():
    r = Rig()
    r.ring()
    r.engine.snooze()
    r.k.volume = 25
    r.refire()
    r.engine.dismiss()
    assert r.k.volume == 25 and r.k.now_playing["file"] == "/m/a.mkv"


def test_re_ring_with_new_media_replaces_whole_snapshot():
    r = Rig()
    r.ring()
    r.engine.snooze()
    r.k.start_playing(OTHER)
    r.refire()
    r.engine.dismiss()
    assert r.k.now_playing["file"] == OTHER["file"]


def test_re_ring_shows_ui_and_takes_over_again_with_same_reason():
    pb = mock_playback()
    r = Rig(playback=pb)
    r.ring()
    r.snooze_and_refire()
    assert pb.take_over.call_count == 2
    assert pb.take_over.call_args.kwargs["reason"] == "scheduled"
    assert [e[0] for e in r.ui.events].count("show_ringing") == 2
    assert [e[0] for e in r.ui.events].count("wake_screen") == 2


def test_snooze_uses_config_flags():
    pb = mock_playback()
    r = Rig(playback=pb, restore_volume=False, override_mute=False)
    r.ring()
    r.engine.snooze()
    kwargs = pb.restore.call_args.kwargs
    assert kwargs["resume_media"] is False
    assert kwargs["restore_volume"] is False and kwargs["restore_mute"] is False


# --- auto stop -----------------------------------------------------------------------

def test_auto_stop_after_minutes():
    r = Rig()
    r.ring(at=(6, 30, 0))
    r.tick_at(6, 59, 59)
    assert r.state == "ringing"
    r.tick_at(7, 0, 0)
    assert r.state == "idle"
    assert r.restored()


def test_auto_stop_counts_from_each_ringing_period():
    r = Rig()
    r.ring(at=(6, 30, 0))
    r.engine.snooze()
    r.refire()  # re-rings at 06:39:00, so auto-stop is due at 07:09:00
    r.tick_at(7, 8, 59)
    assert r.state == "ringing"
    r.tick_at(7, 9, 0)
    assert r.state == "idle"


# --- test rings ----------------------------------------------------------------------

def test_fire_test_uses_reason_test():
    pb = mock_playback()
    r = Rig(playback=pb)
    assert r.engine.fire_test("a1")
    assert pb.take_over.call_args.kwargs["reason"] == "test"
    assert r.engine.fire_test("nope") is False
    r.engine.dismiss()
    assert pb.stop_alarm_sound.call_args.kwargs["reason"] == "test"
    assert pb.restore.call_args.kwargs["reason"] == "test"


def test_fire_test_refused_while_ringing_or_snoozed():
    r = Rig()
    r.ring()
    assert r.engine.fire_test("a1") is False
    r.engine.snooze()
    assert r.engine.fire_test("a1") is False


def test_fire_test_works_for_disabled_alarm_and_survives_ticks():
    pb = mock_playback()
    r = Rig(playback=pb, alarms=[make_alarm(enabled=False)])
    assert r.engine.fire_test("a1")
    r.tick_at(6, 0, 5)
    assert r.state == "ringing"
    assert r.engine.status()["alarm_id"] == "a1"


def test_test_ring_ends_when_alarm_deleted():
    r = Rig()
    assert r.engine.fire_test("a1")
    r.cfg["alarms"] = []
    r.tick_at(6, 0, 5)
    assert r.state == "idle"


def test_test_ring_never_dedupes_or_signals_one_shot():
    r = Rig()
    r.cfg["alarms"] = [make_alarm(one_shot_date="2026-11-16")]
    assert r.engine.fire_test("a1")
    r.engine.dismiss()
    assert r.done == []
    r.tick_at(6, 30, 0)  # the real 06:30 still rings after a test
    assert r.state == "ringing"


def test_sound_failure_notifies_but_keeps_ringing():
    pb = mock_playback()
    pb.take_over.return_value = False
    r = Rig(playback=pb)
    r.ring()
    assert r.ui.events_contain("notify") and r.state == "ringing"
    assert r.ui.notifies == ["Alarm sound failed to start"]


# --- config changes while ringing ----------------------------------------------------

def test_alarm_deleted_or_disabled_while_ringing_dismisses():
    r = Rig()
    r.ring()
    r.cfg["alarms"] = []
    r.tick_at(6, 30, 5)
    assert r.state == "idle" and r.restored()

    r = Rig()
    r.ring()
    r.cfg["alarms"][0]["enabled"] = False
    r.tick_at(6, 30, 5)
    assert r.state == "idle" and r.restored()


@pytest.mark.parametrize("how, one_shot, expected_done", [
    ("deleted", None, []),
    ("disabled", None, []),
    ("deleted", "2026-11-16", []),
    ("disabled", "2026-11-16", ["a1"]),
])
def test_alarm_removed_while_snoozed_cancels_without_touching_playback(how, one_shot,
                                                                      expected_done):
    r = Rig()
    r.cfg["alarms"] = [make_alarm(one_shot_date=one_shot)]
    r.ring()
    r.engine.snooze()
    r.k.start_playing(OTHER)  # the user starts something else during the snooze
    r.k.volume = 33
    calls_before = len(r.k.calls)
    if how == "deleted":
        r.cfg["alarms"] = []
    else:
        r.cfg["alarms"][0]["enabled"] = False
    r.tick_at(6, 39, 10)
    assert r.state == "idle"
    assert r.k.calls[calls_before:] == []
    assert r.k.now_playing["file"] == OTHER["file"] and r.k.volume == 33
    assert r.ui.events[-1] == ("show_idle",)
    assert r.done == expected_done


def test_alarm_removed_while_snoozed_never_calls_stop_or_restore_or_retakes():
    pb = mock_playback()
    r = Rig(playback=pb)
    r.ring()
    r.engine.snooze()
    stops, restores = pb.stop_alarm_sound.call_count, pb.restore.call_count
    r.cfg["alarms"][0]["enabled"] = False
    r.tick_at(6, 39, 10)
    assert r.state == "idle" and pb.take_over.call_count == 1
    assert (pb.stop_alarm_sound.call_count, pb.restore.call_count) == (stops, restores)


def test_config_is_read_fresh_on_every_call():
    r = Rig()
    r.ring()
    r.cfg["alarms"][0]["snooze_minutes"] = 2
    r.engine.snooze()
    assert r.engine.status()["next_fire"].startswith("2026-11-16T06:32:00")


# --- one-shot ------------------------------------------------------------------------

def test_one_shot_disabled_when_alarm_ends_not_at_fire():
    r = Rig()
    ring_one_shot(r)
    assert r.done == []
    r.engine.dismiss()
    assert r.done == ["a1"]
    assert r.ui.events[-1] == ("show_idle",)


def test_one_shot_also_disabled_after_auto_stop_and_max_snooze_dismiss():
    r = Rig()
    ring_one_shot(r)
    r.tick_at(7, 0, 0)
    assert r.state == "idle" and r.done == ["a1"]

    r = Rig()
    ring_one_shot(r)
    for _ in range(3):
        r.snooze_and_refire()
    assert r.done == []
    assert r.engine.snooze()
    assert r.state == "idle" and r.done == ["a1"]


def test_one_shot_done_after_disabled_while_ringing_but_not_after_deletion():
    r = Rig()
    ring_one_shot(r)
    r.cfg["alarms"][0]["enabled"] = False
    r.tick_at(6, 30, 5)
    assert r.done == ["a1"]

    r = Rig()
    ring_one_shot(r)
    r.cfg["alarms"] = []
    r.tick_at(6, 30, 5)
    assert r.done == []


def test_recurring_alarm_does_not_signal_one_shot():
    r = Rig()
    r.ring()
    r.engine.dismiss()
    assert r.done == []


# --- missed alarms and persistence ---------------------------------------------------

def test_missed_alarms_raise_one_summary_notification():
    r = Rig(alarms=[make_alarm(), make_alarm(id="a2", label="Second", time="08:00")])
    r.tick_at(6, 0, 0)
    r.tick_at(9, 0, 0)
    assert r.state == "idle"
    assert r.ui.notifies == ["Missed 2 alarms"]
    r.tick_at(9, 0, 1)
    assert r.ui.notifies == ["Missed 2 alarms"]


def test_single_missed_alarm_names_label_and_time():
    r = Rig()
    r.tick_at(6, 0, 0)
    r.tick_at(9, 0, 0)
    assert r.ui.notifies == ["Missed alarm: Weekday wake-up 06:30"]


def test_restart_uses_persisted_last_tick():
    r = Rig(store=MemoryStore(D(6, 0, 0)), start=D(6, 32, 0))
    r.engine.tick()
    assert r.state == "ringing"  # 06:30 is within the 5 minute grace

    r = Rig(store=MemoryStore(D(6, 0, 0)), start=D(6, 40, 0))
    r.engine.tick()
    assert r.state == "idle" and r.ui.notifies[-1].startswith("Missed alarm")


def test_stored_tick_in_the_future_is_ignored():
    r = Rig(store=MemoryStore(D(23, 0, 0)), start=D(6, 40, 0))
    r.engine.tick()
    assert r.state == "idle" and r.ui.notifies == []


def test_persisted_gap_is_capped_at_seven_days():
    r = Rig(store=MemoryStore(D(12, 0, 0) - timedelta(days=60)), start=D(12, 0, 0))
    r.engine.tick()
    # Tue-Fri of the week before plus today's 06:30, not 60 days of occurrences
    assert r.ui.notifies == ["Missed 5 alarms"]


def test_last_tick_saved_at_most_once_per_minute():
    r = Rig()
    r.tick_at(6, 0, 0)
    r.tick_at(6, 0, 30)
    r.tick_at(6, 0, 59)
    assert r.store.saves == [D(6, 0, 0)]
    r.tick_at(6, 1, 0)
    assert r.store.saves == [D(6, 0, 0), D(6, 1, 0)]


# --- status, next alarm, robustness --------------------------------------------------

def test_status_shapes():
    r = Rig()
    assert r.engine.status() == {"state": "idle", "alarm_id": None, "snoozes_used": 0,
                                 "next_fire": "2026-11-16T06:30:00"}
    r.ring()
    s = r.engine.status()
    assert (s["state"], s["alarm_id"], s["snoozes_used"]) == ("ringing", "a1", 0)
    assert s["next_fire"] == "2026-11-17T06:30:00"


def test_status_next_fire_none_without_alarms():
    r = Rig(alarms=[])
    assert r.engine.status()["next_fire"] is None
    assert r.engine.next_alarm() is None


def test_next_alarm_delegates_to_scheduler():
    r = Rig()
    assert r.engine.next_alarm() == ("a1", D(6, 30, 0))


def test_tick_never_raises():
    r = Rig()
    calls = {"n": 0}

    def broken():
        calls["n"] += 1
        raise RuntimeError("config unreadable")

    r.engine._get_config = broken
    r.engine.tick()
    assert calls["n"] == 1


def test_tick_survives_playback_failure():
    pb = mock_playback()
    pb.tick.side_effect = RuntimeError("boom")
    r = Rig(playback=pb)
    r.tick_at(6, 1, 0)


@pytest.mark.parametrize("name", ["dismiss", "snooze"])
def test_calls_from_another_thread_are_serialised(name):
    import threading
    r = Rig()
    r.ring()
    results = []
    t = threading.Thread(target=lambda: results.append(getattr(r.engine, name)()))
    t.start()
    t.join(5)
    assert results == [True]


# --- the alarm rings even when the player state cannot be read ---------------------------

def test_snapshot_failure_at_fire_still_rings_and_does_not_touch_volume_at_dismiss():
    r = Rig()
    r.k.fail_rpc = {"Application.GetProperties"}
    r.ring()
    assert ("play_file", "/s/custom.wav") in r.k.calls
    r.k.fail_rpc = set()
    r.k.volume, r.k.muted = 33, True
    calls_before = len(r.k.calls)
    assert r.engine.dismiss()
    after = [c[0] for c in r.k.calls[calls_before:]]
    assert "Application.SetVolume" not in after and "Application.SetMute" not in after
    assert (r.k.volume, r.k.muted) == (33, True)
    assert r.state == "idle"


def test_unknown_volume_is_not_restored_at_snooze_or_dismiss():
    pb = mock_playback()
    pb.snapshot.side_effect = RuntimeError("no answer")
    r = Rig(playback=pb)
    r.ring()
    r.engine.snooze()
    kwargs = pb.restore.call_args.kwargs
    assert kwargs["restore_volume"] is False and kwargs["restore_mute"] is False
    pb.snapshot.side_effect = None
    pb.snapshot.return_value = NO_MEDIA
    r.refire()
    r.engine.dismiss()  # still unknown: the re-ring snapshot was taken after the alarm changed it
    kwargs = pb.restore.call_args.kwargs
    assert kwargs["restore_volume"] is False and kwargs["restore_mute"] is False


def test_fire_test_with_failing_snapshot_returns_true_and_rings():
    r = Rig()
    r.k.fail_rpc = {"Application.GetProperties"}
    assert r.engine.fire_test("a1") is True
    assert r.state == "ringing" and ("play_file", "/s/custom.wav") in r.k.calls


def test_failing_snapshot_at_re_ring_still_re_rings_and_keeps_old_snapshot():
    r = Rig()
    r.ring()
    r.engine.snooze()
    r.k.fail_rpc = {"Application.GetProperties"}
    plays = [c for c in r.k.calls if c[0] == "play_file"]
    r.refire()
    assert len([c for c in r.k.calls if c[0] == "play_file"]) == len(plays) + 1
    r.k.fail_rpc = set()
    r.engine.dismiss()
    assert r.k.now_playing["file"] == "/m/a.mkv" and r.k.volume == 50


def test_raising_resolve_sound_plays_the_default_sound():
    r = Rig()

    def broken(sound):
        raise RuntimeError("no such sound")

    r.engine = r.new_engine(resolve_sound=broken)
    r.ring()
    assert [c for c in r.k.calls if c[0] == "play_file"][0] == ("play_file", "/s/default.wav")
    assert r.ui.notifies == []


def test_resolve_sound_receives_exactly_the_alarms_sound_dict():
    seen = []

    def resolver(sound):
        seen.append(sound)
        return "/s/custom.wav"

    r = Rig()
    r.cfg["alarms"][0]["sound"] = {"type": "custom", "id": "x"}
    r.engine = r.new_engine(resolve_sound=resolver)
    r.ring()
    assert seen == [{"type": "custom", "id": "x"}]
    assert [c for c in r.k.calls if c[0] == "play_file"][0] == ("play_file", "/s/custom.wav")


def test_alarm_without_a_sound_key_plays_the_default_sound():
    r = Rig()
    del r.cfg["alarms"][0]["sound"]
    r.ring()
    assert [c for c in r.k.calls if c[0] == "play_file"][0] == ("play_file", "/s/default.wav")


def test_bad_volume_field_uses_default_ramp():
    pb = mock_playback()
    r = Rig(playback=pb)
    r.cfg["alarms"][0]["volume"] = None
    r.ring()
    ramp = pb.take_over.call_args.kwargs["ramp"]
    assert (ramp.start, ramp.end, ramp.ramp_seconds) == (20, 80, 60)


def test_raising_take_over_notifies_and_stays_ringing():
    pb = mock_playback()
    pb.take_over.side_effect = RuntimeError("kodi gone")
    r = Rig(playback=pb)
    r.ring()
    assert r.state == "ringing" and r.ui.notifies == ["Alarm sound failed to start"]
    assert r.engine.dismiss() and r.state == "idle"


def test_raising_playback_tick_does_not_stop_a_due_alarm():
    pb = mock_playback()
    pb.tick.side_effect = RuntimeError("boom")
    r = Rig(playback=pb)
    r.tick_at(6, 30, 0)
    assert r.state == "ringing"
    assert r.store.saves  # the last tick is still persisted


def test_missed_notify_still_happens_when_playback_tick_fails():
    pb = mock_playback()
    pb.tick.side_effect = RuntimeError("boom")
    r = Rig(playback=pb)
    r.tick_at(6, 0, 0)
    r.tick_at(9, 0, 0)
    assert r.ui.notifies == ["Missed alarm: Weekday wake-up 06:30"]


def test_failing_occurrence_does_not_drop_the_missed_notify_or_get_marked_fired():
    r = Rig(alarms=[make_alarm(), make_alarm(id="a2", label="Second", time="06:20")])
    r.tick_at(6, 0, 0)

    def broken(cfg, alarm, reason):
        raise RuntimeError("cannot ring")

    r.engine._begin_ring = broken
    r.tick_at(6, 33, 0)  # 06:30 is due (within grace), 06:20 is missed
    assert r.ui.notifies == ["Missed alarm: Second 06:20"]
    assert ("a1", D(6, 30, 0)) not in r.engine._fired


def test_dismiss_over_fake_kodi_ends_at_the_pre_alarm_volume(monkeypatch):
    monkeypatch.setattr("resources.lib.playback.time.sleep", lambda s: None)
    k = FakeKodi(VIDEO, volume=15)
    clock = [D(6, 0)]
    cfg = make_cfg([make_alarm(time="06:01", days=[1], volume={"start": 5, "end": 25, "ramp_seconds": 20})])
    engine = AlarmEngine(lambda: cfg, Playback(k), FakeUi(), lambda s: "/s/a.wav", "/s/d.wav",
                         MemoryStore(), lambda i: None, now=lambda: clock[0])
    engine.tick()
    clock[0] = D(6, 1, 1)
    engine.tick()
    assert engine.status()["state"] == "ringing" and k.volume != 15
    assert engine.dismiss()
    assert k.volume == 15 and k.now_playing["file"] == "/m/a.mkv"


# --- overflow robustness: an absurd number never leaves the engine ringing in silence ------------

def test_absurd_snooze_minutes_acts_as_dismiss_and_restores():
    r = Rig()
    r.ring()
    r.cfg["alarms"][0]["snooze_minutes"] = 10 ** 10  # bypasses the validator on purpose
    assert r.engine.snooze() is True
    assert r.state == "idle" and r.restored()
    assert r.ui.events[-1] == ("show_idle",)


def test_absurd_auto_stop_minutes_ends_the_alarm():
    r = Rig()
    r.ring()
    r.cfg["alarms"][0]["auto_stop_minutes"] = 10 ** 30
    r.tick_at(6, 30, 5)
    assert r.state == "idle" and r.restored()


def test_absurd_grace_minutes_does_not_silence_scheduled_alarms():
    r = Rig(grace_minutes=10 ** 13)
    r.tick_at(6, 29, 59)
    r.tick_at(6, 30, 0)
    assert r.state == "ringing"

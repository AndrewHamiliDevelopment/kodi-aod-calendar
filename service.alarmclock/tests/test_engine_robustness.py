"""Engine robustness (final review R1 m3 to m8): backup alarms, clock jumps, steady deadlines, restore flags."""
from __future__ import annotations

from datetime import timedelta

import pytest

from resources.lib import log, scheduler
from resources.lib.engine import MAX_CATCH_UP
from tests.helpers import T, make_alarm
from tests.test_engine import D, VIDEO, Rig, mock_playback

EVERY_DAY = [1, 2, 3, 4, 5, 6, 7]


@pytest.fixture
def infos(monkeypatch):
    lines = []
    monkeypatch.setattr(log, "info", lambda msg, *args: lines.append(msg % args if args else msg))
    return lines


def at(r, when):
    """Move the rig's wall clock and run one engine tick."""
    r.clock = when
    r.engine.tick()


def backup_rig(**kw):
    return Rig(alarms=[make_alarm(), make_alarm(id="b", label="Backup", time="06:35")], **kw)


# --- m3: an alarm due while another is active is not dropped ------------------------------------------

def test_a_backup_alarm_due_while_the_first_is_snoozed_rings_when_the_first_is_cancelled(infos):
    r = backup_rig()
    r.ring()                                              # A rings at 06:30
    assert r.engine.snooze()                              # snoozed to 06:39
    at(r, D(6, 35, 0))                                    # B is due: kept pending
    assert r.state == "snoozed" and r.engine.status()["alarm_id"] == "a1"
    assert any("alarm b" in line and "pending" in line for line in infos)
    r.clock = D(6, 36, 0)
    assert r.engine.dismiss()                             # A is cancelled
    at(r, D(6, 36, 1))
    assert r.state == "ringing" and r.engine.status()["alarm_id"] == "b"
    assert any("alarm b" in line and "rings now" in line for line in infos)
    assert r.ui.events[-2:] == [("show_ringing", "Backup", "b"), ("wake_screen",)]
    r.engine.dismiss()
    at(r, D(6, 36, 2))
    assert r.state == "idle"                              # and it rang once


def test_a_pending_alarm_is_logged_once_not_every_second(infos):
    r = backup_rig()
    r.ring()
    for second in range(5):
        at(r, D(6, 35, second))
    assert len([line for line in infos if "pending" in line]) == 1


def test_a_pending_alarm_is_not_dropped_while_another_alarm_is_still_active():
    """The grace window of a pending alarm counts from when the engine returns to idle, not from its due time."""
    r = backup_rig()
    r.ring()
    at(r, D(6, 35, 0))
    at(r, D(6, 40, 1))                                    # more than 5 minutes after B was due, but A is still ringing
    assert r.ui.notifies == []
    assert r.engine.status()["alarm_id"] == "a1"
    r.clock = D(6, 41, 0)
    r.engine.dismiss()
    at(r, D(6, 41, 1))
    assert r.state == "ringing" and r.engine.status()["alarm_id"] == "b"      # B rings at once
    r.engine.dismiss()
    at(r, D(6, 41, 2))
    assert r.state == "idle" and r.ui.notifies == []


def test_a_backup_due_four_minutes_into_a_snooze_rings_when_that_alarm_ends():
    r = Rig(alarms=[make_alarm(), make_alarm(id="b", label="Backup", time="06:34")])   # grace 5, snooze 9 (the defaults)
    r.ring()
    assert r.engine.snooze()                              # A snoozed to 06:39
    at(r, D(6, 34, 0))                                    # B is due four minutes into the snooze
    r.clock = D(6, 40, 0)
    assert r.engine.dismiss()                             # A is cancelled at 06:40, six minutes after B was due
    at(r, D(6, 40, 1))
    assert r.state == "ringing" and r.engine.status()["alarm_id"] == "b"


def test_a_backup_waits_through_the_snooze_and_the_second_ring_of_the_first_alarm():
    r = Rig(alarms=[make_alarm(), make_alarm(id="b", label="Backup", time="06:34")])
    r.ring()
    assert r.engine.snooze()                              # A snoozed to 06:39
    at(r, D(6, 34, 0))                                    # B due four minutes into the snooze
    r.refire()                                            # A rings again at 06:39 (B is five minutes old)
    at(r, D(6, 41, 0))
    assert r.engine.status()["alarm_id"] == "a1" and r.ui.notifies == []
    r.clock = D(6, 42, 0)
    r.engine.dismiss()
    at(r, D(6, 42, 1))
    assert r.state == "ringing" and r.engine.status()["alarm_id"] == "b"


def test_a_backup_due_long_before_the_first_alarm_is_dismissed_rings_at_once():
    r = backup_rig()
    r.ring()
    at(r, D(6, 35, 0))                                    # B due, pending
    at(r, D(6, 50, 0))                                    # A has rung for 20 minutes (auto-stop is 30)
    assert r.engine.status()["alarm_id"] == "a1"
    r.clock = D(6, 50, 5)
    r.engine.dismiss()
    at(r, D(6, 50, 6))
    assert r.engine.status()["alarm_id"] == "b" and r.state == "ringing"


def test_two_backups_queue_and_ring_one_after_another():
    r = Rig(alarms=[make_alarm(), make_alarm(id="b", label="B", time="06:35"), make_alarm(id="c", label="C", time="06:36")])
    r.ring()
    at(r, D(6, 35, 0))
    at(r, D(6, 36, 0))
    r.clock = D(6, 50, 0)
    r.engine.dismiss()
    at(r, D(6, 50, 1))
    assert r.engine.status()["alarm_id"] == "b"
    at(r, D(6, 50, 30))
    assert r.engine.status()["alarm_id"] == "b"           # C keeps waiting behind B
    r.clock = D(6, 52, 0)
    r.engine.dismiss()
    at(r, D(6, 52, 1))
    assert r.engine.status()["alarm_id"] == "c" and r.state == "ringing"
    r.engine.dismiss()
    at(r, D(6, 52, 2))
    assert r.state == "idle" and r.ui.notifies == []


def test_a_pending_alarm_that_is_deleted_or_disabled_meanwhile_does_not_ring():
    for change in ("delete", "disable"):
        r = backup_rig()
        r.ring()
        at(r, D(6, 35, 0))
        if change == "delete":
            r.cfg["alarms"] = [r.cfg["alarms"][0]]
        else:
            r.cfg["alarms"][1]["enabled"] = False
        r.engine.dismiss()
        at(r, D(6, 36, 0))
        assert r.state == "idle", change
        assert r.ui.notifies == [], change


def test_several_pending_alarms_ring_in_order_while_within_grace():
    r = Rig(alarms=[make_alarm(), make_alarm(id="b", label="B", time="06:31"),
                    make_alarm(id="c", label="C", time="06:32")])
    r.ring()
    at(r, D(6, 31, 0))
    at(r, D(6, 32, 0))
    assert r.engine.status()["alarm_id"] == "a1"
    r.engine.dismiss()
    at(r, D(6, 33, 0))
    assert r.engine.status()["alarm_id"] == "b"
    r.engine.dismiss()
    at(r, D(6, 33, 1))
    assert r.engine.status()["alarm_id"] == "c"
    r.engine.dismiss()
    at(r, D(6, 33, 2))
    assert r.state == "idle"


def test_a_test_ring_does_not_swallow_a_scheduled_alarm_due_meanwhile():
    r = Rig(start=D(6, 29, 0))
    assert r.engine.fire_test("a1")
    at(r, D(6, 30, 0))
    assert r.engine.status()["alarm_id"] == "a1" and r.state == "ringing"   # still the test ring
    r.engine.dismiss()
    at(r, D(6, 30, 1))
    assert r.state == "ringing"                                              # now the scheduled one


# --- m4: a huge clock jump does a bounded amount of work --------------------------------------------------

def test_a_clock_jump_from_1970_to_2026_catches_up_at_most_seven_days_with_one_summary(monkeypatch):
    r = Rig(start=T(1970, 1, 1, 0, 0, 0), alarms=[make_alarm(time="00:10", days=EVERY_DAY)])
    r.engine.tick()
    seen = []
    real = scheduler.due_fires
    monkeypatch.setattr(scheduler, "due_fires", lambda alarms, start, now, grace: seen.append((start, now))
                        or real(alarms, start, now, grace))
    r.clock = D(6, 0, 0)
    r.engine.tick()
    assert seen == [(D(6, 0, 0) - MAX_CATCH_UP, D(6, 0, 0))]
    assert r.state == "idle"
    assert r.ui.notifies == ["Missed 7 alarms"]
    r.clock = D(6, 0, 1)
    r.engine.tick()
    assert r.ui.notifies == ["Missed 7 alarms"]           # nothing left over for the next tick


def test_a_normal_catch_up_start_is_the_last_check():
    r = Rig()
    r.tick_at(6, 29, 0)
    r.tick_at(6, 33, 0)                                   # within grace: rings, no summary
    assert r.state == "ringing" and r.ui.notifies == []


# --- m5: snooze and auto-stop run on the steady clock ---------------------------------------------------------

class Steady:
    def __init__(self, value=1000.0):
        self.value = value

    def __call__(self):
        return self.value


def steady_rig(**kw):
    steady = Steady()
    start = kw.pop("start", T(2026, 11, 1, 1, 50, 0))
    alarms = kw.pop("alarms", [make_alarm(time="01:55", days=EVERY_DAY)])
    r = Rig(alarms=alarms, start=start, mono=steady, **kw)
    return r, steady


def test_a_snooze_across_a_dst_fall_back_keeps_its_length():
    r, steady = steady_rig()
    at(r, T(2026, 11, 1, 1, 55, 0))
    assert r.state == "ringing"
    assert r.engine.snooze()                               # nine minutes: due at mono 1540, wall time shown 02:04
    assert r.engine.status()["next_fire"] == "2026-11-01T02:04:00"
    steady.value += 60
    at(r, T(2026, 11, 1, 1, 0, 0))                         # fall-back: the wall clock is an hour behind
    steady.value = 1539
    at(r, T(2026, 11, 1, 1, 8, 59))
    assert r.state == "snoozed"                            # the wall clock alone would keep it asleep for ~55 more minutes
    steady.value = 1540
    at(r, T(2026, 11, 1, 1, 9, 0))
    assert r.state == "ringing"


def test_a_wall_clock_step_back_of_an_hour_during_a_snooze_still_rings_on_time():
    r2, steady2 = steady_rig(alarms=[make_alarm(time="03:00", days=EVERY_DAY)], start=T(2026, 11, 1, 2, 55, 0))
    at(r2, T(2026, 11, 1, 3, 0, 0))
    assert r2.state == "ringing" and r2.engine.snooze()
    steady2.value += 120
    at(r2, T(2026, 11, 1, 2, 2, 0))                        # an NTP correction: an hour back
    assert r2.state == "snoozed"
    steady2.value = 1000 + 540 - 1
    at(r2, T(2026, 11, 1, 2, 10, 59))
    assert r2.state == "snoozed"
    steady2.value = 1000 + 540
    at(r2, T(2026, 11, 1, 2, 11, 0))                       # the wall deadline (03:09) is far away: the steady one fires
    assert r2.state == "ringing"


def test_a_forward_wall_step_or_a_suspend_rings_a_snooze_at_once():
    r, steady = steady_rig()
    at(r, T(2026, 11, 1, 1, 55, 0))
    assert r.engine.snooze()                               # wall deadline 02:04, steady deadline 1540
    steady.value += 30
    at(r, T(2026, 11, 1, 1, 59, 0))
    assert r.state == "snoozed"
    at(r, T(2026, 11, 1, 3, 0, 0))                         # the box slept: the steady clock stood at 1030
    assert r.state == "ringing"


def test_a_forward_wall_clock_step_does_not_auto_stop_a_ringing_alarm():
    r, steady = steady_rig()
    at(r, T(2026, 11, 1, 1, 55, 0))
    assert r.state == "ringing"                            # auto-stop after 30 minutes: steady 1000 + 1800
    steady.value += 100
    at(r, T(2026, 11, 1, 2, 35, 0))                        # an NTP correction: 40 minutes forward, past the wall deadline
    assert r.state == "ringing"
    steady.value = 2799
    at(r, T(2026, 11, 1, 2, 40, 0))
    assert r.state == "ringing"
    steady.value = 2800
    at(r, T(2026, 11, 1, 2, 41, 0))                        # the steady clock decides
    assert r.state == "idle"


def test_a_dst_spring_forward_keeps_the_ring_length():
    r, steady = steady_rig(start=T(2026, 3, 8, 1, 50, 0))
    at(r, T(2026, 3, 8, 1, 55, 0))
    assert r.state == "ringing"
    steady.value += 240
    at(r, T(2026, 3, 8, 3, 59, 0))                         # 02:00 became 03:00: the wall clock jumped an hour
    assert r.state == "ringing"
    steady.value = 1000 + 1799
    at(r, T(2026, 3, 8, 4, 24, 59))
    assert r.state == "ringing"
    steady.value = 1000 + 1800
    at(r, T(2026, 3, 8, 4, 25, 0))
    assert r.state == "idle"


def test_a_suspend_during_a_ring_leaves_the_auto_stop_late_and_the_alarm_audible():
    r, steady = steady_rig()
    at(r, T(2026, 11, 1, 1, 55, 0))
    steady.value += 10
    at(r, T(2026, 11, 1, 4, 0, 0))                         # the box slept for two hours: the steady clock stood still
    assert r.state == "ringing" and r.k.now_playing is not None      # still audible
    steady.value = 1000 + 1800
    at(r, T(2026, 11, 1, 4, 1, 0))
    assert r.state == "idle"


def test_auto_stop_follows_the_steady_clock_when_the_wall_clock_steps_back():
    r, steady = steady_rig()
    at(r, T(2026, 11, 1, 1, 55, 0))
    steady.value = 2799
    at(r, T(2026, 11, 1, 0, 30, 0))                        # and back
    assert r.state == "ringing"
    steady.value = 2800
    at(r, T(2026, 11, 1, 0, 31, 0))
    assert r.state == "idle"


def test_without_a_steady_clock_auto_stop_follows_the_wall_clock():
    r = Rig()
    r.ring()
    r.tick_at(6, 59, 59)
    assert r.state == "ringing"
    r.tick_at(7, 0, 0)
    assert r.state == "idle"


def test_without_a_steady_clock_the_wall_clock_decides():
    r = Rig()
    r.ring()
    assert r.engine.snooze()
    r.tick_at(6, 38, 59)
    assert r.state == "snoozed"
    r.tick_at(6, 39, 0)
    assert r.state == "ringing"


# --- m7/m8: restore flags are captured when the sound takes over -------------------------------------------------

def test_toggling_override_mute_mid_ring_does_not_change_the_restore():
    r = Rig(volume=40, muted=True, override_mute=True)
    r.ring()
    assert r.k.muted is False                              # the alarm unmuted
    r.cfg["playback"]["override_mute"] = False             # the user flips the setting while it rings
    r.engine.dismiss()
    assert r.k.muted is True and r.k.volume == 40


def test_toggling_restore_volume_and_resume_mid_ring_does_not_change_the_restore():
    r = Rig(volume=40)
    r.ring()
    r.cfg["playback"]["restore_volume"] = False
    r.cfg["playback"]["resume_after_alarm"] = False
    r.engine.dismiss()
    assert r.k.volume == 40 and r.k.now_playing["file"] == VIDEO["file"]


def test_a_setting_that_was_off_at_take_over_stays_off_at_restore():
    r = Rig(volume=40, muted=True, override_mute=False, restore_volume=False)
    r.ring()
    r.cfg["playback"]["override_mute"] = True
    r.cfg["playback"]["restore_volume"] = True
    r.engine.dismiss()
    assert r.k.volume != 40 and r.k.muted is True


def test_the_snooze_restore_uses_the_captured_flags_and_a_re_ring_captures_again():
    pb = mock_playback()
    r = Rig(playback=pb, override_mute=True)
    r.ring()
    r.cfg["playback"]["override_mute"] = False
    assert r.engine.snooze()
    assert pb.restore.call_args.kwargs["restore_mute"] is True
    r.refire()                                             # the new take-over sees the current setting
    assert pb.take_over.call_args.kwargs["override_mute"] is False
    r.cfg["playback"]["override_mute"] = True
    r.engine.dismiss()
    assert pb.restore.call_args.kwargs["restore_mute"] is False


def test_the_failing_media_read_still_restores_the_volume_at_dismiss():
    r = Rig(volume=50, muted=True)
    r.k.fail_rpc.add("Player.GetItem")
    r.ring()
    assert r.k.volume != 50
    r.engine.dismiss()
    assert r.k.volume == 50 and r.k.muted is True

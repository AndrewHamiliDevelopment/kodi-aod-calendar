from __future__ import annotations

import os

import pytest

import default
import service
from resources.lib import ipc
from tests.fakes import FakeKodi
from tests.helpers import T

SENDER = "service.alarmclock"


class Clock:
    def __init__(self, value):
        self.value = value

    def __call__(self):
        return self.value


def ringing_engine():
    """An engine built at 06:00 whose bootstrap alarm (06:01) has just started ringing."""
    clock = Clock(T(2026, 11, 16, 6, 0))
    engine = service.build(FakeKodi(), now=clock)
    engine.tick()
    clock.value = T(2026, 11, 16, 6, 1, 1)
    engine.tick()
    assert engine.status()["state"] == "ringing"
    return engine


def test_build_returns_ticking_engine_with_one_alarm():
    engine = service.build(FakeKodi(), now=lambda: T(2026, 11, 16, 6, 0))
    assert engine.next_alarm() is not None and engine.status()["state"] == "idle"
    engine.tick()


def test_bootstrap_alarm_is_one_minute_ahead():
    engine = service.build(FakeKodi(), now=lambda: T(2026, 11, 16, 6, 0))
    assert engine.next_alarm() == ("bootstrap", T(2026, 11, 16, 6, 1))


def test_build_without_bootstrap_alarm_has_no_alarms():
    engine = service.build(FakeKodi(), now=lambda: T(2026, 11, 16, 6, 0), bootstrap_alarm=False)
    assert engine.next_alarm() is None
    engine.tick()


def test_bootstrap_alarm_rings_at_its_minute():
    ringing_engine()


def test_default_sound_path_exists():
    assert os.path.isfile(service.DEFAULT_SOUND_PATH)


def test_bootstrap_flag_path_is_in_the_addon_data_dir():
    assert os.path.basename(service.bootstrap_flag_path()) == "bootstrap_alarm"


def test_handle_snooze_command_snoozes():
    engine = ringing_engine()
    service.handle_notification(engine, SENDER, "Other.command", '{"cmd": "snooze"}')
    assert engine.status()["state"] == "snoozed"


def test_handle_dismiss_command_dismisses():
    engine = ringing_engine()
    service.handle_notification(engine, SENDER, "Other.command", '{"cmd": "dismiss"}')
    assert engine.status()["state"] == "idle"


def test_handle_ignores_foreign_sender():
    engine = ringing_engine()
    service.handle_notification(engine, "other.addon", "Other.command", '{"cmd": "dismiss"}')
    assert engine.status()["state"] == "ringing"


def test_handle_ignores_garbage_payload_without_raising():
    engine = ringing_engine()
    service.handle_notification(engine, SENDER, "Other.command", "{not json")
    service.handle_notification(engine, SENDER, "Other.command", None)
    assert engine.status()["state"] == "ringing"


def test_handle_ignores_close_aod_and_config_changed():
    engine = ringing_engine()
    service.handle_notification(engine, SENDER, "Other.command", '{"cmd": "close_aod"}')
    service.handle_notification(engine, SENDER, "Other.config_changed", "")
    assert engine.status()["state"] == "ringing"


def test_handle_swallows_engine_exceptions():
    class Broken:
        def snooze(self):
            raise RuntimeError("boom")

    service.handle_notification(Broken(), SENDER, "Other.command", '{"cmd": "snooze"}')


@pytest.mark.parametrize("cmd", ipc.COMMANDS)
def test_default_main_forwards_ipc_commands(monkeypatch, cmd):
    sent = []
    monkeypatch.setattr(ipc, "send_command", sent.append)
    default.main(["default.py", cmd])
    assert sent == [cmd]


@pytest.mark.parametrize("argv", [["default.py"], ["default.py", "aod"], ["default.py", "bogus"]])
def test_default_main_ignores_other_arguments(monkeypatch, argv):
    sent = []
    monkeypatch.setattr(ipc, "send_command", sent.append)
    default.main(argv)
    assert sent == []


@pytest.mark.parametrize("flag_exists, expect_alarm", [(False, False), (True, True)])
def test_run_arms_bootstrap_alarm_only_when_flag_file_exists(monkeypatch, tmp_path, flag_exists,
                                                             expect_alarm):
    flag = tmp_path / "bootstrap_alarm"
    if flag_exists:
        flag.write_text("")
    monkeypatch.setattr(service, "bootstrap_flag_path", lambda: str(flag))
    built = []
    real_build = service.build

    def spy_build(*args, **kwargs):
        engine = real_build(FakeKodi(), *args[1:], **kwargs)
        built.append(engine)
        return engine

    monkeypatch.setattr(service, "build", spy_build)
    waits = []
    monkeypatch.setattr(service.AlarmMonitor, "waitForAbort",
                        lambda self, timeout=0: waits.append(timeout) or len(waits) > 2,
                        raising=False)
    service.run()
    assert (built[0].next_alarm() is not None) == expect_alarm
    assert waits == [1, 1, 1]

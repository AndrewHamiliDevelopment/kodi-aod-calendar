from __future__ import annotations

import json
import os

import pytest

import default
import service
from resources.lib import ipc
from tests.fakes import FakeKodi
from tests.helpers import T, make_alarm, make_cfg
from tests.test_service_config import FakeUi

SENDER = "service.alarmclock"


class Clock:
    def __init__(self, value):
        self.value = value

    def __call__(self):
        return self.value


@pytest.fixture
def ringing_engine(tmp_path):
    """An engine built at 06:00 whose alarm (06:01, every day) has just started ringing."""
    path = tmp_path / "config.json"
    path.write_text(json.dumps(make_cfg([make_alarm(time="06:01", days=[1, 2, 3, 4, 5, 6, 7])])))
    clock = Clock(T(2026, 11, 16, 6, 0))
    engine = service.build(str(tmp_path), FakeKodi(), now=clock, ui=FakeUi()).engine
    engine.tick()
    clock.value = T(2026, 11, 16, 6, 1, 1)
    engine.tick()
    assert engine.status()["state"] == "ringing"
    return engine


def test_default_sound_path_exists():
    assert os.path.isfile(service.DEFAULT_SOUND_PATH)


def test_handle_snooze_command_snoozes(ringing_engine):
    engine = ringing_engine
    service.handle_notification(engine, SENDER, "Other.command", '{"cmd": "snooze"}')
    assert engine.status()["state"] == "snoozed"


def test_handle_dismiss_command_dismisses(ringing_engine):
    engine = ringing_engine
    service.handle_notification(engine, SENDER, "Other.command", '{"cmd": "dismiss"}')
    assert engine.status()["state"] == "idle"


def test_handle_ignores_foreign_sender(ringing_engine):
    engine = ringing_engine
    service.handle_notification(engine, "other.addon", "Other.command", '{"cmd": "dismiss"}')
    assert engine.status()["state"] == "ringing"


def test_handle_ignores_garbage_payload_without_raising(ringing_engine):
    engine = ringing_engine
    service.handle_notification(engine, SENDER, "Other.command", "{not json")
    service.handle_notification(engine, SENDER, "Other.command", None)
    assert engine.status()["state"] == "ringing"


def test_handle_ignores_close_aod_and_config_changed(ringing_engine):
    engine = ringing_engine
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

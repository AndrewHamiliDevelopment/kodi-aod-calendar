from __future__ import annotations

import json
import os
from datetime import timedelta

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


def test_handle_dismiss_command_also_cancels_a_snoozed_alarm(ringing_engine):
    engine = ringing_engine
    service.handle_notification(engine, SENDER, "Other.command", '{"cmd": "snooze"}')
    assert engine.status()["state"] == "snoozed"
    service.handle_notification(engine, SENDER, "Other.command", '{"cmd": "dismiss"}')
    assert engine.status()["state"] == "idle"


class Mono:
    """A float monotonic clock for the stale-dismiss guard."""

    def __init__(self):
        self.now = 500.0

    def __call__(self):
        return self.now


def ipc_cmd(engine, cmd, guard):
    service.handle_notification(engine, SENDER, "Other.command", '{"cmd": "%s"}' % cmd, guard)


def test_an_ipc_dismiss_right_after_an_ipc_snooze_is_ignored(ringing_engine):
    clock = Mono()
    guard = service.StaleDismissGuard(clock)
    engine = ringing_engine
    ipc_cmd(engine, "snooze", guard)
    assert engine.status()["state"] == "snoozed"
    clock.now += 0.4
    ipc_cmd(engine, "dismiss", guard)                    # the key repeat / second press behind the snooze
    assert engine.status()["state"] == "snoozed"
    clock.now += 0.59
    ipc_cmd(engine, "dismiss", guard)
    assert engine.status()["state"] == "snoozed"          # 0.99 s after the snooze: still inside the window
    clock.now += 0.51
    ipc_cmd(engine, "dismiss", guard)                    # 1.5 s after: a real cancel
    assert engine.status()["state"] == "idle"


def test_the_ignored_dismiss_is_logged_at_info(ringing_engine, monkeypatch):
    lines = []
    monkeypatch.setattr(service.log, "info", lambda fmt, *a: lines.append(fmt % a))
    clock = Mono()
    guard = service.StaleDismissGuard(clock)
    ipc_cmd(ringing_engine, "snooze", guard)              # the snooze path logs its own restore lines: count only ours
    ipc_cmd(ringing_engine, "dismiss", guard)
    ignored = [line for line in lines if "ignoring a dismiss" in line]
    assert len(ignored) == 1 and "snooze" in ignored[0]
    clock.now += 1.5
    del lines[:]
    ipc_cmd(ringing_engine, "dismiss", guard)             # after the window the dismiss acts and logs nothing of the kind
    assert [line for line in lines if "ignoring a dismiss" in line] == []
    assert ringing_engine.status()["state"] == "idle"


def test_a_rest_dismiss_right_after_an_ipc_snooze_always_cancels(ringing_engine):
    guard = service.StaleDismissGuard(Mono())
    ipc_cmd(ringing_engine, "snooze", guard)
    assert ringing_engine.status()["state"] == "snoozed"
    assert ringing_engine.dismiss() is True              # what POST /api/alarm/dismiss calls: no guard on that path
    assert ringing_engine.status()["state"] == "idle"


def test_the_guard_only_starts_when_a_snooze_really_happened_and_a_ringing_dismiss_is_not_delayed(ringing_engine):
    clock = Mono()
    guard = service.StaleDismissGuard(clock)
    ipc_cmd(ringing_engine, "dismiss", guard)            # no snooze before: the dismiss acts at once
    assert ringing_engine.status()["state"] == "idle"
    ipc_cmd(ringing_engine, "snooze", guard)             # refused (idle): must not arm the guard
    assert guard.is_stale_dismiss() is False


def test_the_monitor_passes_ipc_commands_through_its_guard(ringing_engine):
    clock = Mono()
    monitor = service.AlarmMonitor(ringing_engine, None, service.StaleDismissGuard(clock))
    monitor.onNotification(SENDER, "Other.command", '{"cmd": "snooze"}')
    monitor.onNotification(SENDER, "Other.command", '{"cmd": "dismiss"}')
    assert ringing_engine.status()["state"] == "snoozed"
    clock.now += 1.5
    monitor.onNotification(SENDER, "Other.command", '{"cmd": "dismiss"}')
    assert ringing_engine.status()["state"] == "idle"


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


@pytest.fixture
def launched(monkeypatch):
    from resources.lib.aod import window
    calls = []
    monkeypatch.setattr(window, "run_aod", lambda auto_opened=False: calls.append(auto_opened))
    return calls


@pytest.mark.parametrize("argv,auto", [(["default.py"], False), (["default.py", "aod"], False),
                                       (["default.py", "aod", "auto"], True)])
def test_default_main_launches_the_window(monkeypatch, launched, argv, auto):
    sent = []
    monkeypatch.setattr(ipc, "send_command", sent.append)
    default.main(argv)
    assert launched == [auto]
    assert sent == []


@pytest.mark.parametrize("cmd", ipc.COMMANDS)
def test_default_main_commands_do_not_launch_the_window(monkeypatch, launched, cmd):
    monkeypatch.setattr(ipc, "send_command", lambda c: None)
    default.main(["default.py", cmd])
    assert launched == []


def test_default_main_ignores_unknown_arguments(monkeypatch, launched):
    sent = []
    monkeypatch.setattr(ipc, "send_command", sent.append)
    default.main(["default.py", "bogus"])
    assert sent == [] and launched == []


def test_default_main_survives_a_failing_window(monkeypatch):
    from resources.lib.aod import window

    def boom(auto_opened=False):
        raise RuntimeError("no window")

    monkeypatch.setattr(window, "run_aod", boom)
    default.main(["default.py", "aod"])  # logged, never raised


class SpyOpener:
    def __init__(self, log, fail=False):
        self.log = log
        self.fail = fail

    def tick(self):
        self.log.append("auto_open")
        if self.fail:
            raise RuntimeError("opener broke")
        return False


class SpyEngine:
    def __init__(self, log):
        self.log = log

    def tick(self):
        self.log.append("engine")


def make_services(tmp_path, opener, ringing_opener=None):
    return service.build(str(tmp_path), FakeKodi(), now=Clock(T(2026, 11, 16, 6, 0)), ui=FakeUi(),
                         auto_opener=opener, ringing_opener=ringing_opener)


def test_poll_ticks_the_auto_opener_after_the_engine(tmp_path):
    log = []
    services = make_services(tmp_path, SpyOpener(log))
    services.engine = SpyEngine(log)
    services.poll()
    assert log == ["engine", "auto_open"]


def test_poll_survives_a_raising_auto_opener(tmp_path):
    log = []
    services = make_services(tmp_path, SpyOpener(log, fail=True))
    services.engine = SpyEngine(log)
    services.poll()
    services.poll()
    assert log == ["engine", "auto_open", "engine", "auto_open"]


def test_poll_auto_opener_runs_even_if_the_engine_fails(tmp_path):
    log = []
    services = make_services(tmp_path, SpyOpener(log))

    class BrokenEngine:
        def tick(self):
            raise RuntimeError("engine broke")

    services.engine = BrokenEngine()
    services.poll()
    assert log == ["auto_open"]


def test_build_makes_a_default_auto_opener(tmp_path):
    services = service.build(str(tmp_path), FakeKodi(), now=Clock(T(2026, 11, 16, 6, 0)), ui=FakeUi())
    assert services.auto_opener is not None
    assert services.auto_opener.tick() is False  # Kodistubs reports setting 0: never opens


def test_default_auto_opener_reads_the_setting_fresh_each_time(monkeypatch):
    import xbmcaddon
    created = []
    values = iter([0, 7])

    class FreshAddon:
        def __init__(self):
            created.append(self)

        def getSettingInt(self, key):
            assert key == "auto_open_idle_minutes"
            return next(values)

    monkeypatch.setattr(xbmcaddon, "Addon", FreshAddon)
    assert service.read_auto_open_minutes() == 0
    assert service.read_auto_open_minutes() == 7
    assert len(created) == 2


def test_run_clears_a_stale_aod_open_flag_before_the_loop(monkeypatch, tmp_path):
    import xbmc
    import xbmcaddon
    import xbmcvfs
    events = []
    monkeypatch.setattr(xbmcvfs, "translatePath", lambda p: str(tmp_path))
    monkeypatch.setattr(ipc, "publish_aod_open", lambda is_open: events.append(("aod_open", is_open)))

    class OneShotMonitor:
        def __init__(self, engine, on_settings_changed=None):
            pass

        def waitForAbort(self, t):
            events.append(("wait",))
            return len(events) > 3

    class NoopServices:
        class store:
            @staticmethod
            def get():
                return {"alarms": []}

        engine = None

        def poll(self):
            events.append(("poll",))

    monkeypatch.setattr(service, "build", lambda data_dir: NoopServices())
    monkeypatch.setattr(service, "AlarmMonitor", OneShotMonitor)
    service.run()
    assert events[0] == ("aod_open", False)
    assert ("poll",) in events


class SpyRingingOpener:
    def __init__(self, log, fail=False):
        self.log = log
        self.fail = fail

    def tick(self):
        self.log.append("ringing_open")
        if self.fail:
            raise RuntimeError("ringing opener broke")
        return False


def test_poll_ticks_the_ringing_opener_after_the_engine_and_auto_opener(tmp_path):
    log = []
    services = make_services(tmp_path, SpyOpener(log), SpyRingingOpener(log))
    services.engine = SpyEngine(log)
    services.poll()
    assert log == ["engine", "auto_open", "ringing_open"]


def test_poll_survives_a_raising_ringing_opener_and_still_ticks_the_engine(tmp_path):
    log = []
    services = make_services(tmp_path, SpyOpener(log), SpyRingingOpener(log, fail=True))
    services.engine = SpyEngine(log)
    services.poll()
    services.poll()
    assert log == ["engine", "auto_open", "ringing_open"] * 2


def test_a_raising_auto_opener_does_not_stop_the_ringing_opener(tmp_path):
    log = []
    services = make_services(tmp_path, SpyOpener(log, fail=True), SpyRingingOpener(log))
    services.engine = SpyEngine(log)
    services.poll()
    assert log == ["engine", "auto_open", "ringing_open"]


def test_build_makes_a_default_ringing_opener_with_the_alarm_launch_flag(monkeypatch, tmp_path):
    launched = []
    monkeypatch.setattr(ipc, "read_ringing", lambda: {"label": "x"})
    monkeypatch.setattr(ipc, "is_aod_open", lambda: False)
    monkeypatch.setattr(ipc, "open_aod", lambda auto=False: launched.append(auto))
    clock = Clock(T(2026, 11, 16, 6, 0))
    services = service.build(str(tmp_path), FakeKodi(), now=clock, ui=FakeUi())
    assert services.ringing_opener is not None
    services.ringing_opener.tick()
    clock.value = clock.value + timedelta(seconds=2)
    assert services.ringing_opener.tick() is True
    assert launched == [True]                           # auto=True, like show_ringing


def test_run_clears_stale_aod_open_ringing_and_snooze_before_the_loop(monkeypatch, tmp_path):
    import xbmcvfs
    events = []
    monkeypatch.setattr(xbmcvfs, "translatePath", lambda p: str(tmp_path))
    monkeypatch.setattr(ipc, "publish_aod_open", lambda is_open: events.append(("aod_open", is_open)))
    monkeypatch.setattr(ipc, "publish_ringing", lambda info: events.append(("ringing", info)))
    monkeypatch.setattr(ipc, "publish_snooze", lambda until: events.append(("snooze", until)))
    monkeypatch.setattr(ipc, "clear_calendar_polled", lambda: events.append(("calendar_polled", None)))

    class OneShotMonitor:
        def __init__(self, engine, on_settings_changed=None):
            pass

        def waitForAbort(self, t):
            return True

    class NoopServices:
        class store:
            @staticmethod
            def get():
                return {"alarms": []}

        engine = None

        def poll(self):
            events.append(("poll",))

    monkeypatch.setattr(service, "build", lambda data_dir: NoopServices())
    monkeypatch.setattr(service, "AlarmMonitor", OneShotMonitor)
    service.run()
    assert events == [("aod_open", False), ("ringing", None), ("snooze", None), ("calendar_polled", None)]


def test_a_failing_stale_clear_does_not_stop_the_others_or_the_service(monkeypatch, tmp_path):
    import xbmcvfs
    events = []
    monkeypatch.setattr(xbmcvfs, "translatePath", lambda p: str(tmp_path))

    def boom(*a):
        raise RuntimeError("no window")

    monkeypatch.setattr(ipc, "publish_aod_open", boom)
    monkeypatch.setattr(ipc, "publish_ringing", lambda info: events.append(("ringing", info)))
    monkeypatch.setattr(ipc, "publish_snooze", lambda until: events.append(("snooze", until)))
    monkeypatch.setattr(ipc, "clear_calendar_polled", lambda: events.append(("calendar_polled", None)))

    class OneShotMonitor:
        def __init__(self, engine, on_settings_changed=None):
            pass

        def waitForAbort(self, t):
            return True

    class NoopServices:
        class store:
            @staticmethod
            def get():
                return {"alarms": []}

        engine = None

        def poll(self):
            pass

    monkeypatch.setattr(service, "build", lambda data_dir: NoopServices())
    monkeypatch.setattr(service, "AlarmMonitor", OneShotMonitor)
    service.run()
    assert events == [("ringing", None), ("snooze", None), ("calendar_polled", None)]


def test_build_provides_the_media_store_for_the_web_server(tmp_path):
    from resources.lib.media import Media
    services = service.build(str(tmp_path), FakeKodi(), now=Clock(T(2026, 11, 16, 6, 0)), ui=FakeUi())
    assert isinstance(services.media, Media)
    assert services.media.path_for("a" * 32) is None       # no server is started by build


def test_build_sweeps_leftover_upload_files(tmp_path):
    (tmp_path / "media").mkdir()
    (tmp_path / "sounds").mkdir()
    for store in ("media", "sounds"):
        (tmp_path / store / "index.json").write_text('{"blobs": []}')   # a healthy index: the sweep may run
    (tmp_path / "media" / "x.part").write_bytes(b"1")
    os.utime(tmp_path / "media" / "x.part", (1, 1))                   # long abandoned
    (tmp_path / "media" / ("a" * 32 + ".png")).write_bytes(b"2")     # an orphan: no index entry
    (tmp_path / "sounds" / ("b" * 32 + ".wav")).write_bytes(b"3")
    service.build(str(tmp_path), FakeKodi(), now=Clock(T(2026, 11, 16, 6, 0)), ui=FakeUi())
    assert os.listdir(tmp_path / "media") == ["index.json"] and os.listdir(tmp_path / "sounds") == ["index.json"]


def test_the_default_auto_opener_is_wired_with_the_music_ports(tmp_path):
    services = service.build(str(tmp_path), FakeKodi(), ui=FakeUi())
    opener = services.auto_opener
    assert opener._read_music is not None and opener._playing_kind == services.playback.playing_kind


# --- run(): recovery after the clears, shutdown before the web server stops -------------------------------

class SpyLifecycleEngine:
    def __init__(self, events, fail_shutdown=False):
        self.events = events
        self.fail_shutdown = fail_shutdown

    def recover(self):
        self.events.append(("recover",))

    def shutdown(self):
        self.events.append(("shutdown",))
        if self.fail_shutdown:
            raise RuntimeError("shutdown blew up")


def run_with_lifecycle(monkeypatch, tmp_path, fail_shutdown=False, alarm_loop_error=False):
    import xbmcvfs
    events = []
    monkeypatch.setattr(xbmcvfs, "translatePath", lambda p: str(tmp_path))
    monkeypatch.setattr(ipc, "publish_aod_open", lambda is_open: events.append(("aod_open", is_open)))
    monkeypatch.setattr(ipc, "publish_ringing", lambda info: events.append(("ringing", info)))
    monkeypatch.setattr(ipc, "publish_snooze", lambda until: events.append(("snooze", until)))

    class Web:
        def __init__(self, *args, **kwargs):
            pass

        def start_async(self):
            events.append(("web_start",))

        def stop(self):
            events.append(("web_stop",))

        def on_settings_changed(self):
            pass

    class OneShotMonitor:
        def __init__(self, engine, on_settings_changed=None):
            pass

        def waitForAbort(self, t):
            if alarm_loop_error:
                raise RuntimeError("loop failed")
            return True

    class Services:
        class store:
            @staticmethod
            def get():
                return {"alarms": []}

        engine = SpyLifecycleEngine(events, fail_shutdown)

        def poll(self):
            pass

    monkeypatch.setattr(service, "build", lambda data_dir: Services())
    monkeypatch.setattr(service, "AlarmMonitor", OneShotMonitor)
    monkeypatch.setattr(service, "WebController", Web)
    if alarm_loop_error:
        with pytest.raises(RuntimeError):
            service.run()
    else:
        service.run()
    return events


def test_run_recovers_after_clearing_the_stale_properties_and_shuts_down_before_the_web_stops(monkeypatch, tmp_path):
    events = run_with_lifecycle(monkeypatch, tmp_path)
    names = [e[0] for e in events]
    assert names == ["aod_open", "ringing", "snooze", "recover", "web_start", "shutdown", "web_stop"]


def test_run_shuts_the_engine_down_even_when_the_loop_fails(monkeypatch, tmp_path):
    events = run_with_lifecycle(monkeypatch, tmp_path, alarm_loop_error=True)
    assert [e[0] for e in events][-2:] == ["shutdown", "web_stop"]


def test_a_failing_engine_shutdown_does_not_keep_the_web_server_running(monkeypatch, tmp_path):
    events = run_with_lifecycle(monkeypatch, tmp_path, fail_shutdown=True)
    assert [e[0] for e in events][-2:] == ["shutdown", "web_stop"]


# --- upgrade lifecycle: the flag under a live window, the migrated config ------------------------------------

def _run_once(monkeypatch, tmp_path, events):
    """service.run() with a stub service that stops after the stale-state clearing."""
    import xbmcvfs
    monkeypatch.setattr(xbmcvfs, "translatePath", lambda p: str(tmp_path))
    monkeypatch.setattr(ipc, "publish_aod_open", lambda is_open: events.append(("aod_open", is_open)))
    monkeypatch.setattr(ipc, "publish_ringing", lambda info: events.append(("ringing", info)))
    monkeypatch.setattr(ipc, "publish_snooze", lambda until: events.append(("snooze", until)))

    class OneShotMonitor:
        def __init__(self, engine, on_settings_changed=None):
            pass

        def waitForAbort(self, t):
            return True

    class NoopServices:
        class store:
            @staticmethod
            def get():
                return {"alarms": []}

        engine = None

        def poll(self):
            pass

    monkeypatch.setattr(service, "build", lambda data_dir: NoopServices())
    monkeypatch.setattr(service, "AlarmMonitor", OneShotMonitor)
    service.run()


def test_run_keeps_the_aod_open_flag_while_a_window_is_beating(monkeypatch, tmp_path):
    events = []
    monkeypatch.setattr(ipc, "is_aod_window_alive", lambda: True)
    _run_once(monkeypatch, tmp_path, events)
    assert events == [("ringing", None), ("snooze", None)]       # the flag is untouched, the others are still cleared


def test_run_clears_the_aod_open_flag_when_no_window_is_beating(monkeypatch, tmp_path):
    events = []
    monkeypatch.setattr(ipc, "is_aod_window_alive", lambda: False)
    _run_once(monkeypatch, tmp_path, events)
    assert events == [("aod_open", False), ("ringing", None), ("snooze", None)]


def test_run_clears_the_flag_when_the_liveness_check_itself_fails(monkeypatch, tmp_path):
    events = []

    def boom():
        raise RuntimeError("no window")

    monkeypatch.setattr(ipc, "is_aod_window_alive", boom)
    _run_once(monkeypatch, tmp_path, events)
    assert events == [("aod_open", False), ("ringing", None), ("snooze", None)]


def test_a_kept_flag_means_the_ringing_opener_sees_an_open_window_and_launches_nothing(monkeypatch, tmp_path):
    """With the flag kept, the ringing opener (it reads ipc.is_aod_open) never stacks a second window."""
    launched = []
    monkeypatch.setattr(ipc, "is_aod_open", lambda: True)               # the flag survived the service start
    monkeypatch.setattr(ipc, "read_ringing", lambda: {"label": "x"})
    monkeypatch.setattr(ipc, "open_aod", lambda auto=False: launched.append(auto))
    clock = Clock(T(2026, 11, 16, 6, 0))
    services = service.build(str(tmp_path), FakeKodi(), now=clock, ui=FakeUi())
    services.ringing_opener.tick()
    for _ in range(4):
        clock.value = clock.value + timedelta(seconds=3)
        assert services.ringing_opener.tick() is False
    assert launched == []

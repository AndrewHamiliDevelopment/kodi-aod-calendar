"""service.py and the Claude status poller: construction, config-change notices, start and stop ordering."""
from __future__ import annotations

import json
import os

import service
from resources.lib import ipc
from resources.lib.claude_poller import ClaudePoller
from tests.fakes import FakeKodi
from tests.helpers import T
from tests.test_service_boot import Clock, SpyLifecycleEngine
from tests.test_service_config import FakeUi

TOKEN = "TOK-s3cret-0123456789abcdef"
URL = "http://192.168.1.20:8787"


def make_services(tmp_path):
    return service.build(str(tmp_path), FakeKodi(), now=Clock(T(2026, 11, 16, 6, 0)), ui=FakeUi())


class SpyClaude:
    def __init__(self, events=None, fail=False):
        self.events = events if events is not None else []
        self.fail = fail
        self.changed = 0

    def config_changed(self):
        self.changed += 1
        if self.fail:
            raise RuntimeError("poller broke")

    def start(self):
        self.events.append(("claude_start",))

    def stop(self):
        self.events.append(("claude_stop",))


def test_build_makes_a_poller_that_reads_the_claude_section_of_the_config(tmp_path):
    services = make_services(tmp_path)
    assert isinstance(services.claude, ClaudePoller)
    assert services.claude._get_section()["enabled"] is False
    services.store.update(lambda cfg: cfg["claude_bridge"].update({"enabled": True, "url": URL, "token": TOKEN}))
    assert services.claude._get_section() == {"enabled": True, "url": URL, "token": TOKEN, "poll_seconds": 5,
                                              "stale_after_seconds": 30}


def test_build_wires_the_poller_to_the_display_check_and_the_window_property(tmp_path):
    services = make_services(tmp_path)
    assert services.claude._display_open is ipc.is_aod_window_alive          # only a window that is up and beating counts
    assert services.claude._publish is ipc.publish_claude_status


def test_building_the_services_does_not_start_a_thread_or_touch_the_network(tmp_path):
    services = make_services(tmp_path)
    assert services.claude._thread is None and services.claude.status()["polling"] == "off"


def test_poll_tells_the_poller_once_per_config_revision(tmp_path):
    services = make_services(tmp_path)
    spy = services.claude = SpyClaude()
    services.poll()
    services.poll()
    assert spy.changed == 1
    services.store.update(lambda cfg: cfg["claude_bridge"].update({"poll_seconds": 7, "stale_after_seconds": 40}))
    services.poll()
    services.poll()
    assert spy.changed == 2


def test_a_config_file_edited_by_hand_reaches_the_poller_too(tmp_path):
    services = make_services(tmp_path)
    spy = services.claude = SpyClaude()
    services.poll()
    cfg = services.store.get()
    cfg["claude_bridge"].update({"enabled": True, "url": URL, "token": TOKEN})
    path = os.path.join(str(tmp_path), "config.json")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(cfg, fh)
    os.utime(path, (1, 1))
    services.poll()
    assert spy.changed == 2


def test_both_pollers_are_told_once_per_config_revision(tmp_path):
    services = make_services(tmp_path)
    calendar, claude = SpyClaude(), SpyClaude()
    services.calendar, services.claude = calendar, claude
    services.poll()
    services.poll()
    assert (calendar.changed, claude.changed) == (1, 1)
    services.store.update(lambda cfg: cfg["claude_bridge"].update({"poll_seconds": 8, "stale_after_seconds": 40}))
    services.poll()
    assert (calendar.changed, claude.changed) == (2, 2)


def test_a_failing_poller_notice_never_stops_the_tick(tmp_path):
    services = make_services(tmp_path)
    services.claude = SpyClaude(fail=True)
    ticks = []

    class Engine:
        def tick(self):
            ticks.append(1)

    services.engine = Engine()
    services.poll()
    services.poll()
    assert ticks == [1, 1]


def test_poll_works_without_a_poller(tmp_path):
    services = make_services(tmp_path)
    services.claude = None
    services.poll()


def test_api_deps_hand_the_poller_to_the_routes(tmp_path):
    services = make_services(tmp_path)
    deps = service.api_deps(services, settings=None)
    assert deps.claude is services.claude


def run_with_claude(monkeypatch, tmp_path, with_claude=True, fail_stop=False):
    import xbmcvfs
    events = []
    monkeypatch.setattr(xbmcvfs, "translatePath", lambda p: str(tmp_path))
    monkeypatch.setattr(ipc, "publish_aod_open", lambda is_open: None)
    monkeypatch.setattr(ipc, "publish_ringing", lambda info: None)
    monkeypatch.setattr(ipc, "publish_snooze", lambda until: None)
    monkeypatch.setattr(ipc, "clear_claude_status", lambda: events.append(("claude_clear",)))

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
            return True

    class StopFails(SpyClaude):
        def stop(self):
            super().stop()
            raise RuntimeError("stop blew up")

    class Services:
        class store:
            @staticmethod
            def get():
                return {"alarms": []}

        engine = SpyLifecycleEngine(events)
        calendar = None
        claude = (StopFails(events) if fail_stop else SpyClaude(events)) if with_claude else None

        def poll(self):
            pass

    monkeypatch.setattr(service, "build", lambda data_dir: Services())
    monkeypatch.setattr(service, "AlarmMonitor", OneShotMonitor)
    monkeypatch.setattr(service, "WebController", Web)
    service.run()
    return [e[0] for e in events]


def test_run_clears_a_stale_property_first_then_starts_the_poller_after_the_web_server_and_stops_it_before_the_web_server(
        monkeypatch, tmp_path):
    names = run_with_claude(monkeypatch, tmp_path)
    assert names == ["claude_clear", "recover", "web_start", "claude_start", "shutdown", "claude_stop", "web_stop"]


def test_run_works_for_services_without_a_poller(monkeypatch, tmp_path):
    assert run_with_claude(monkeypatch, tmp_path, with_claude=False) == [
        "claude_clear", "recover", "web_start", "shutdown", "web_stop"]


def test_a_poller_that_fails_to_stop_does_not_keep_the_web_server_running(monkeypatch, tmp_path):
    assert run_with_claude(monkeypatch, tmp_path, fail_stop=True)[-2:] == ["claude_stop", "web_stop"]


def test_a_failing_clear_does_not_stop_the_service(monkeypatch, tmp_path):
    import xbmcvfs
    monkeypatch.setattr(xbmcvfs, "translatePath", lambda p: str(tmp_path))
    events = []

    def boom():
        raise RuntimeError("no window")

    monkeypatch.setattr(ipc, "clear_claude_status", boom)
    monkeypatch.setattr(ipc, "publish_aod_open", lambda is_open: None)
    monkeypatch.setattr(ipc, "publish_ringing", lambda info: None)
    monkeypatch.setattr(ipc, "publish_snooze", lambda until: None)

    class OneShotMonitor:
        def __init__(self, engine, on_settings_changed=None):
            pass

        def waitForAbort(self, t):
            return True

    class Web:
        def __init__(self, *args, **kwargs):
            pass

        def start_async(self):
            events.append("web_start")

        def stop(self):
            events.append("web_stop")

        def on_settings_changed(self):
            pass

    class Services:
        class store:
            @staticmethod
            def get():
                return {"alarms": []}

        engine = None
        calendar = None
        claude = SpyClaude()

        def poll(self):
            pass

    monkeypatch.setattr(service, "build", lambda data_dir: Services())
    monkeypatch.setattr(service, "AlarmMonitor", OneShotMonitor)
    monkeypatch.setattr(service, "WebController", Web)
    service.run()
    assert events == ["web_start", "web_stop"]

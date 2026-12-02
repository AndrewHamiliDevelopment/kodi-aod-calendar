"""service.py and the calendar poller: construction, config-change notices, start and stop ordering."""
from __future__ import annotations

import json
import os

import service
from resources.lib import calendar_cache, ipc
from resources.lib.ical_poller import CalendarPoller
from tests.fakes import FakeKodi
from tests.helpers import T
from tests.test_service_boot import Clock, SpyLifecycleEngine
from tests.test_service_config import FakeUi


def make_services(tmp_path):
    return service.build(str(tmp_path), FakeKodi(), now=Clock(T(2026, 11, 16, 6, 0)), ui=FakeUi())


class SpyCalendar:
    def __init__(self, events=None, fail=False):
        self.events = events if events is not None else []
        self.fail = fail
        self.changed = 0

    def config_changed(self):
        self.changed += 1
        if self.fail:
            raise RuntimeError("poller broke")

    def start(self):
        self.events.append(("calendar_start",))

    def stop(self):
        self.events.append(("calendar_stop",))


def test_build_makes_a_poller_that_reads_the_feeds_of_the_config_and_writes_next_to_it(tmp_path):
    services = make_services(tmp_path)
    assert isinstance(services.calendar, CalendarPoller)
    assert services.calendar._cache_path == os.path.join(str(tmp_path), calendar_cache.CACHE_FILE)
    assert services.calendar.status() == []
    services.store.update(lambda cfg: cfg["aod"]["calendar"]["feeds"].append(
        {"name": "Work", "url": "https://cal.example.com/a.ics"}))
    rows = services.calendar.status()
    assert [(r["name"], r["enabled"], r["poll_minutes"]) for r in rows] == [("Work", True, 30)]


def test_build_wires_the_poller_to_the_window_property_the_tv_reads(tmp_path):
    services = make_services(tmp_path)
    assert services.calendar._publish is ipc.publish_calendar_polled


def test_building_the_services_does_not_start_a_thread_or_touch_the_network(tmp_path):
    services = make_services(tmp_path)
    assert services.calendar._thread is None and not os.path.exists(services.calendar._cache_path)


def test_poll_tells_the_poller_once_per_config_revision(tmp_path):
    services = make_services(tmp_path)
    spy = services.calendar = SpyCalendar()
    services.poll()
    services.poll()
    assert spy.changed == 1                                                   # the first poll, nothing since
    services.store.update(lambda cfg: cfg["aod"].__setitem__("mode", "analog"))
    services.poll()
    services.poll()
    assert spy.changed == 2


def test_a_config_file_edited_by_hand_reaches_the_poller_too(tmp_path):
    services = make_services(tmp_path)
    spy = services.calendar = SpyCalendar()
    services.poll()
    cfg = services.store.get()
    cfg["aod"]["calendar"]["feeds"] = [{"id": "f1", "name": "Hand", "url": "https://h.example/a.ics", "color": "#4FC3F7",
                                        "enabled": True, "poll_minutes": 20}]
    path = os.path.join(str(tmp_path), "config.json")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(cfg, fh)
    os.utime(path, (1, 1))                                                    # make the signature differ for sure
    services.poll()
    assert spy.changed == 2


def test_a_failing_poller_notice_never_stops_the_tick(tmp_path):
    services = make_services(tmp_path)
    services.calendar = SpyCalendar(fail=True)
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
    services.calendar = None
    services.poll()


def test_api_deps_hand_the_poller_to_the_routes(tmp_path):
    services = make_services(tmp_path)
    deps = service.api_deps(services, settings=None)
    assert deps.calendar is services.calendar


def run_with_calendar(monkeypatch, tmp_path, with_calendar=True, fail_stop=False):
    import xbmcvfs
    events = []
    monkeypatch.setattr(xbmcvfs, "translatePath", lambda p: str(tmp_path))
    monkeypatch.setattr(ipc, "publish_aod_open", lambda is_open: None)
    monkeypatch.setattr(ipc, "publish_ringing", lambda info: None)
    monkeypatch.setattr(ipc, "publish_snooze", lambda until: None)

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

    class StopFails(SpyCalendar):
        def stop(self):
            super().stop()
            raise RuntimeError("stop blew up")

    class Services:
        class store:
            @staticmethod
            def get():
                return {"alarms": []}

        engine = SpyLifecycleEngine(events)
        calendar = (StopFails(events) if fail_stop else SpyCalendar(events)) if with_calendar else None

        def poll(self):
            pass

    monkeypatch.setattr(service, "build", lambda data_dir: Services())
    monkeypatch.setattr(service, "AlarmMonitor", OneShotMonitor)
    monkeypatch.setattr(service, "WebController", Web)
    service.run()
    return [e[0] for e in events]


def test_run_starts_the_poller_after_the_web_server_and_stops_it_between_the_engine_and_the_web_server(monkeypatch, tmp_path):
    names = run_with_calendar(monkeypatch, tmp_path)
    assert names == ["recover", "web_start", "calendar_start", "shutdown", "calendar_stop", "web_stop"]


def test_run_works_for_services_without_a_poller(monkeypatch, tmp_path):
    assert run_with_calendar(monkeypatch, tmp_path, with_calendar=False) == ["recover", "web_start", "shutdown", "web_stop"]


def test_a_poller_that_fails_to_stop_does_not_keep_the_web_server_running(monkeypatch, tmp_path):
    assert run_with_calendar(monkeypatch, tmp_path, fail_stop=True)[-2:] == ["calendar_stop", "web_stop"]

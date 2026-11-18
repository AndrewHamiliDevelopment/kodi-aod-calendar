from __future__ import annotations

import os
import time

import pytest


@pytest.fixture
def us_eastern():
    """Run the test with the process time zone set to US Eastern (DST rules fixed by POSIX string)."""
    if not hasattr(time, "tzset"):
        pytest.skip("time.tzset is not available on this platform")
    old = os.environ.get("TZ")
    os.environ["TZ"] = "EST5EDT,M3.2.0,M11.1.0"
    time.tzset()
    try:
        yield
    finally:
        if old is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = old
        time.tzset()


class _NoWebController:
    """Stands in for service.WebController in tests that run service.run(): no real server, no settings access."""

    def __init__(self, *args, **kwargs):
        pass

    def start(self):
        pass

    def start_async(self):
        pass

    def stop(self):
        pass

    def on_settings_changed(self):
        pass


@pytest.fixture(autouse=True)
def no_real_web_server(request, monkeypatch):
    """Tests never start the real web server by accident; tests marked `real_web` (test_service_web.py) do."""
    if request.node.get_closest_marker("real_web") is None:
        import service
        monkeypatch.setattr(service, "WebController", _NoWebController, raising=False)


@pytest.fixture(autouse=True)
def debug_logging_off(monkeypatch):
    """The Kodi stub answers True to every getSettingBool: keep debug logging off (the default) unless a test turns it on."""
    from resources.lib import log
    monkeypatch.setattr(log, "_read_debug_setting", lambda: False)
    log.reset_debug_cache()
    yield
    log.reset_debug_cache()

"""Task 21: the web server started from the service (settings, generated password, lifecycle, isolation).

Alarms come first: every test that starts, breaks or restarts the server also proves the one-second loop
(`Services.poll()`) still fires alarms.
"""
from __future__ import annotations

import http.client
import json
import os
import socket
import threading
import time

import pytest
import xbmc
import xbmcaddon

import service
from tests import blobs
from tests.fakes import FakeKodi
from tests.helpers import T, make_alarm, make_cfg
from tests.test_service_boot import Clock
from tests.test_service_config import FakeUi

pytestmark = pytest.mark.real_web

PW = "correct-horse-battery"
EVERY_DAY = [1, 2, 3, 4, 5, 6, 7]


class FakeSettings:
    """Dict-backed SettingsPort; `values` is the live settings store the tests edit."""

    def __init__(self, **values):
        values.setdefault("web_ui_password", PW)
        self.values = dict(values)
        self.set_calls = []
        self.fail_set = False

    def get_bool(self, key, default=False):
        value = self.values.get(key, default)
        return value if isinstance(value, bool) else default

    def get_int(self, key, default=0):
        value = self.values.get(key, default)
        return value if isinstance(value, int) and not isinstance(value, bool) else default

    def get_str(self, key, default=""):
        value = self.values.get(key, default)
        return value if isinstance(value, str) else default

    def set_str(self, key, value):
        self.set_calls.append((key, value))
        if self.fail_set:
            raise RuntimeError("settings are read-only")
        self.values[key] = value

    def set_bool(self, key, value):
        self.set_calls.append((key, value))
        if self.fail_set:
            raise RuntimeError("settings are read-only")
        self.values[key] = value


class Notes:
    def __init__(self):
        self.messages = []

    def __call__(self, message):
        self.messages.append(message)


@pytest.fixture
def logged(monkeypatch):
    lines = []
    monkeypatch.setattr(xbmc, "log", lambda msg, level=xbmc.LOGDEBUG: lines.append((level, msg)))
    return lines


@pytest.fixture(autouse=True)
def no_leaks():
    """Every thread a test starts (server, handlers, restart worker) must be gone at the end."""
    before = set(threading.enumerate())
    yield
    deadline = time.time() + 3
    while True:
        leaked = [t for t in threading.enumerate() if t not in before and t.is_alive()]
        if not leaked or time.time() > deadline:
            break
        time.sleep(0.02)
    assert not leaked, "leaked threads: %r" % leaked


@pytest.fixture
def started():
    """Collects every server/controller a test starts and stops them at teardown."""
    things = []
    yield things
    for thing in reversed(things):
        thing.stop()


def free_port():
    with socket.socket() as s:
        s.bind(("0.0.0.0", 0))
        return s.getsockname()[1]


def free_ports(n):
    """n distinct free ports (all held open together so the kernel cannot hand out the same one twice)."""
    socks = []
    try:
        for _ in range(n):
            s = socket.socket()
            s.bind(("0.0.0.0", 0))
            socks.append(s)
        return [s.getsockname()[1] for s in socks]
    finally:
        for s in socks:
            s.close()


@pytest.fixture
def busy_port():
    s = socket.socket()
    s.bind(("0.0.0.0", 0))
    s.listen()
    yield s.getsockname()[1]
    s.close()


def make_svc(tmp_path):
    """Services (real build) with one alarm at 06:01 every day; the clock starts at 06:00."""
    (tmp_path / "config.json").write_text(json.dumps(make_cfg([make_alarm(time="06:01", days=EVERY_DAY)])))
    clock = Clock(T(2026, 11, 16, 6, 0))
    svc = service.build(str(tmp_path), FakeKodi(), now=clock, ui=FakeUi())
    svc.poll()
    return svc, clock


def fire_alarm(svc, clock):
    clock.value = T(2026, 11, 16, 6, 1, 1)
    svc.poll()
    return svc.engine.status()["state"]


def http_call(port, method, path, body=None, token=PW, headers=None):
    hdrs = dict(headers or {})
    data = body
    if isinstance(body, (dict, list)):
        data = json.dumps(body).encode()
        hdrs["Content-Type"] = "application/json"
    if token is not None:
        hdrs["Authorization"] = "Bearer " + token
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        conn.request(method, path, body=data, headers=hdrs)
        r = conn.getresponse()
        return r.status, r.read()
    finally:
        conn.close()


def listening(port):
    try:
        socket.create_connection(("127.0.0.1", port), timeout=1).close()
        return True
    except OSError:
        return False


def all_text(logged, notes=()):
    return "\n".join([m for _, m in logged] + list(notes))


# ---------------------------------------------------------------- ensure_password

def test_password_generated_once_and_persisted():
    s = FakeSettings(web_ui_password="")
    p1 = service.ensure_password(s)
    assert len(p1) >= 12
    assert service.ensure_password(s) == p1 == s.get_str("web_ui_password")
    assert len(s.set_calls) == 1


def test_existing_password_kept():
    s = FakeSettings(web_ui_password="mine-is-long-enough")
    assert service.ensure_password(s) == "mine-is-long-enough"
    assert s.set_calls == []


@pytest.mark.parametrize("blank", ["", "   ", "\t\n"])
def test_blank_password_is_regenerated(blank):
    s = FakeSettings(web_ui_password=blank)
    assert len(service.ensure_password(s)) >= 12 and s.get_str("web_ui_password").strip()


def test_generation_notifies_once_without_the_password(logged):
    s, notes = FakeSettings(web_ui_password=""), Notes()
    pw = service.ensure_password(s, notes)
    service.ensure_password(s, notes)                # already stored: no second notice
    assert len(notes.messages) == 1
    assert notes.messages[0] == service.PASSWORD_NOTICE
    assert len(notes.messages[0]) <= 45                # a longer toast scrolls on the TV
    assert pw not in all_text(logged, notes.messages)


def test_failing_notify_does_not_break_generation():
    def boom(message):
        raise RuntimeError("no gui")

    s = FakeSettings(web_ui_password="")
    assert len(service.ensure_password(s, boom)) >= 12


def test_unsaved_generated_password_is_an_error_without_the_value(logged):
    s = FakeSettings(web_ui_password="")
    s.fail_set = True
    with pytest.raises(Exception) as err:
        service.ensure_password(s)
    assert s.get_str("web_ui_password") == ""
    assert s.set_calls[0][1] not in str(err.value) and s.set_calls[0][1] not in all_text(logged)


def test_short_password_is_allowed_but_warned_about_without_the_value(logged):
    s = FakeSettings(web_ui_password="abc12")
    assert service.ensure_password(s) == "abc12"
    warnings = [m for level, m in logged if level == xbmc.LOGWARNING]
    assert warnings and not any("abc12" in m for m in warnings)
    assert "abc12" not in all_text(logged)


def test_eight_character_password_is_not_warned_about(logged):
    service.ensure_password(FakeSettings(web_ui_password="12345678"))
    assert not [m for level, m in logged if level == xbmc.LOGWARNING]


# ---------------------------------------------------------------- start_web: the alarm loop comes first

def test_disabled_web_ui_returns_none_and_loop_still_fires(tmp_path, logged):
    svc, clock = make_svc(tmp_path)
    notes = Notes()
    assert service.start_web(svc, FakeSettings(web_ui_enabled=False), notes) is None
    assert notes.messages == []
    assert any(level == xbmc.LOGINFO and "disabled" in m for level, m in logged)
    assert fire_alarm(svc, clock) == "ringing"


def test_port_in_use_returns_none_notifies_once_and_loop_survives(tmp_path, busy_port):
    svc, clock = make_svc(tmp_path)
    notes = Notes()
    assert service.start_web(svc, FakeSettings(web_ui_port=busy_port), notes) is None
    assert len(notes.messages) == 1
    assert "port %d is in use" % busy_port in notes.messages[0]
    assert fire_alarm(svc, clock) == "ringing"


def test_empty_password_setting_generates_one_and_the_server_uses_it(tmp_path, started):
    svc, clock = make_svc(tmp_path)
    s, notes = FakeSettings(web_ui_port=free_port(), web_ui_password=""), Notes()
    server = service.start_web(svc, s, notes)
    started.append(server)
    generated = s.get_str("web_ui_password")
    assert len(generated) >= 12 and len(notes.messages) == 1 and generated not in notes.messages[0]
    assert http_call(server.port, "GET", "/api/state", token=generated)[0] == 200
    assert http_call(server.port, "GET", "/api/state", token="")[0] == 401
    assert fire_alarm(svc, clock) == "ringing"


def test_unsavable_generated_password_means_no_web_ui_but_alarms_ring(tmp_path, logged):
    svc, clock = make_svc(tmp_path)
    s, notes = FakeSettings(web_ui_password=""), Notes()
    s.fail_set = True
    assert service.start_web(svc, s, notes) is None
    assert len(notes.messages) == 1
    assert fire_alarm(svc, clock) == "ringing"
    assert s.set_calls[0][1] not in all_text(logged, notes.messages)


@pytest.mark.parametrize("bad", [0, 80, 1023, 65536, 99999, -5])
def test_invalid_port_falls_back_to_the_default_and_notifies_once(tmp_path, started, monkeypatch, bad):
    fallback = free_port()
    monkeypatch.setattr(service, "DEFAULT_WEB_PORT", fallback)
    svc, _ = make_svc(tmp_path)
    notes = Notes()
    server = service.start_web(svc, FakeSettings(web_ui_port=bad), notes)
    started.append(server)
    assert server is not None and server.port == fallback
    assert len(notes.messages) == 1 and str(bad) in notes.messages[0] and str(fallback) in notes.messages[0]


def test_unset_or_garbage_port_uses_the_default_silently(tmp_path, started, monkeypatch):
    fallback = free_port()
    monkeypatch.setattr(service, "DEFAULT_WEB_PORT", fallback)
    svc, _ = make_svc(tmp_path)
    notes = Notes()
    s = FakeSettings(web_ui_port="not a number")        # FakeSettings returns the caller's default
    server = service.start_web(svc, s, notes)
    started.append(server)
    assert server.port == fallback and notes.messages == []


def test_failing_notify_never_breaks_start_web(tmp_path, busy_port):
    svc, clock = make_svc(tmp_path)

    def boom(message):
        raise RuntimeError("no gui")

    assert service.start_web(svc, FakeSettings(web_ui_port=busy_port), boom) is None
    assert fire_alarm(svc, clock) == "ringing"


def test_start_web_never_raises_on_any_failure(tmp_path, logged, monkeypatch):
    svc, clock = make_svc(tmp_path)
    notes = Notes()

    def boom(*a, **k):
        raise RuntimeError("router exploded")

    monkeypatch.setattr(service, "register_routes", boom)
    assert service.start_web(svc, FakeSettings(web_ui_port=free_port()), notes) is None
    assert any(level == xbmc.LOGERROR and "Traceback" in m for level, m in logged)
    assert len(notes.messages) == 1
    assert fire_alarm(svc, clock) == "ringing"


def test_start_web_survives_a_settings_port_that_raises(tmp_path):
    class Broken:
        def get_bool(self, *a, **k):
            raise RuntimeError("addon gone")

    svc, clock = make_svc(tmp_path)
    notes = Notes()
    assert service.start_web(svc, Broken(), notes) is None
    assert fire_alarm(svc, clock) == "ringing"


def test_services_missing_the_media_store_fails_softly(tmp_path):
    svc, clock = make_svc(tmp_path)
    svc.media = None
    assert service.start_web(svc, FakeSettings(web_ui_port=free_port()), Notes()) is None
    assert fire_alarm(svc, clock) == "ringing"


# ---------------------------------------------------------------- wiring

class SpyServer:
    instances = []

    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.started = False
        SpyServer.instances.append(self)

    @property
    def port(self):
        return self.kwargs["port"]

    def start(self):
        self.started = True

    def stop(self):
        self.started = False


def test_server_is_wired_with_the_documented_arguments(tmp_path, monkeypatch):
    SpyServer.instances = []
    monkeypatch.setattr(service, "ApiServer", SpyServer)
    svc, _ = make_svc(tmp_path)
    server = service.start_web(svc, FakeSettings(web_ui_port=4321), Notes())
    kw = server.kwargs
    addon = os.path.dirname(os.path.abspath(service.__file__))
    assert (kw["host"], kw["port"], kw["password"]) == ("0.0.0.0", 4321, PW)
    assert kw["web_root"] == os.path.join(addon, "resources", "web")
    assert kw["builtin_root"] == os.path.join(addon, "resources", "media")
    assert kw["body_deadline"] == 300
    assert server.started
    patterns = {pattern for _, pattern, _, _ in kw["router"].routes}
    assert "/api/alarms" in patterns and "/api/sounds/{filename}" in patterns


def test_the_allowed_host_names_are_read_fresh_from_the_setting(tmp_path, monkeypatch):
    SpyServer.instances = []
    monkeypatch.setattr(service, "ApiServer", SpyServer)
    svc, _ = make_svc(tmp_path)
    settings = FakeSettings(web_ui_port=4321)
    server = service.start_web(svc, settings, Notes())
    allowed = server.kwargs["allowed_hosts"]
    assert allowed() == []                                                  # the default is empty
    settings.values["web_ui_allowed_hosts"] = " Libreelec.LAN, ,libreelec.lan,nas.local:8099 "
    assert allowed() == ["libreelec.lan", "nas.local"]                      # a settings change needs no restart
    settings.values["web_ui_allowed_hosts"] = ""
    assert allowed() == []


def test_one_sounds_and_one_media_object_are_shared_with_the_upload_routes(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(service, "register_upload_routes", lambda router, sounds, media: seen.append((sounds, media)))
    svc, _ = make_svc(tmp_path)
    server = service.start_web(svc, FakeSettings(web_ui_port=free_port()), Notes())
    try:
        assert seen == [(svc.sounds, svc.media)]
        assert seen[0][0] is svc.sounds and seen[0][1] is svc.media
    finally:
        server.stop()


def test_the_url_is_logged_when_the_lan_ip_is_known_and_never_the_password(tmp_path, monkeypatch, logged):
    monkeypatch.setattr(service, "ApiServer", SpyServer)
    monkeypatch.setattr(service, "_lan_ip", lambda: "192.168.1.50")
    svc, _ = make_svc(tmp_path)
    service.start_web(svc, FakeSettings(web_ui_port=4321), Notes())
    assert any(level == xbmc.LOGINFO and "http://192.168.1.50:4321/" in m for level, m in logged)
    assert PW not in all_text(logged)


def test_without_a_lan_ip_only_the_port_is_logged(tmp_path, monkeypatch, logged):
    monkeypatch.setattr(service, "ApiServer", SpyServer)
    monkeypatch.setattr(service, "_lan_ip", lambda: None)
    svc, _ = make_svc(tmp_path)
    service.start_web(svc, FakeSettings(web_ui_port=4321), Notes())
    assert any(level == xbmc.LOGINFO and "4321" in m and "http://" not in m for level, m in logged)


def test_lan_ip_guesses_cheaply_and_never_raises(monkeypatch):
    ip = service._lan_ip()
    assert ip is None or (ip.count(".") == 3 and not ip.startswith(("0.", "127.")))

    def boom(*a, **k):
        raise OSError("no network")

    monkeypatch.setattr(socket, "socket", boom)
    assert service._lan_ip() is None


# ---------------------------------------------------------------- over real HTTP

def test_started_server_serves_the_api_the_web_page_and_uploads(tmp_path, started):
    svc, clock = make_svc(tmp_path)
    server = service.start_web(svc, FakeSettings(web_ui_port=free_port()), Notes())
    started.append(server)
    port = server.port

    status, body = http_call(port, "POST", "/api/alarms", {"label": "Over HTTP", "time": "07:15", "days": [1]})
    assert status == 201, body
    assert "Over HTTP" in [a["label"] for a in svc.store.get()["alarms"]]

    status, body = http_call(port, "PUT", "/api/sounds/ring.wav", blobs.wav(), headers={"Content-Type": "audio/wav"})
    assert status == 201, body
    assert len(svc.sounds.list()) == 2                       # the default plus the upload, in the one shared store

    status, body = http_call(port, "GET", "/", token=None)
    assert status == 200 and b"<title>Alarm Clock</title>" in body and b"js/app.js" in body

    assert http_call(port, "GET", "/api/state", token=None)[0] == 401
    assert http_call(port, "GET", "/api/state", token="wrong")[0] == 401
    status, body = http_call(port, "GET", "/api/state")
    assert status == 200 and PW.encode() not in body
    assert fire_alarm(svc, clock) == "ringing"


def test_a_handler_exception_is_a_500_and_the_loop_keeps_ticking(tmp_path, started, monkeypatch):
    svc, clock = make_svc(tmp_path)
    server = service.start_web(svc, FakeSettings(web_ui_port=free_port()), Notes())
    started.append(server)

    def boom():
        raise RuntimeError("engine status broke")

    real_status = svc.engine.status
    monkeypatch.setattr(svc.engine, "status", boom)
    assert http_call(server.port, "GET", "/api/state")[0] == 500
    monkeypatch.setattr(svc.engine, "status", real_status)
    assert http_call(server.port, "GET", "/api/state")[0] == 200
    assert fire_alarm(svc, clock) == "ringing"


def test_the_loop_keeps_firing_after_the_server_dies(tmp_path, started):
    svc, clock = make_svc(tmp_path)
    server = service.start_web(svc, FakeSettings(web_ui_port=free_port()), Notes())
    started.append(server)
    port = server.port
    server.stop()
    assert not listening(port)
    assert fire_alarm(svc, clock) == "ringing"


# ---------------------------------------------------------------- WebController: lifecycle and restarts

def make_ctl(svc, settings, notes, started, **kw):
    ctl = service.WebController(svc, settings, notes, **kw)
    started.append(ctl)
    return ctl


def test_controller_start_and_stop_are_idempotent_and_bounded(tmp_path, started):
    svc, clock = make_svc(tmp_path)
    port = free_port()
    ctl = make_ctl(svc, FakeSettings(web_ui_port=port), Notes(), started)
    ctl.start()
    ctl.start()                                   # a second start is a no-op, not a second bind
    assert listening(port) and ctl.server is not None
    t0 = time.monotonic()
    ctl.stop()
    ctl.stop()
    assert time.monotonic() - t0 < 2.0
    assert not listening(port) and ctl.server is None
    assert fire_alarm(svc, clock) == "ringing"


def test_stop_without_start_is_fine(tmp_path):
    svc, _ = make_svc(tmp_path)
    service.WebController(svc, FakeSettings(), Notes()).stop()


def test_stop_is_bounded_even_when_the_server_hangs(tmp_path, monkeypatch):
    svc, _ = make_svc(tmp_path)
    release = threading.Event()

    class Hanging(SpyServer):
        def stop(self):
            release.wait(10)

    monkeypatch.setattr(service, "ApiServer", Hanging)
    ctl = service.WebController(svc, FakeSettings(web_ui_port=4321), Notes(), stop_timeout=0.2)
    ctl.start()
    t0 = time.monotonic()
    ctl.stop()
    assert time.monotonic() - t0 < 1.5
    release.set()


def test_a_server_whose_stop_raises_does_not_raise_out_of_the_controller(tmp_path, monkeypatch):
    svc, _ = make_svc(tmp_path)

    class Raising(SpyServer):
        def stop(self):
            raise RuntimeError("stop failed")

    monkeypatch.setattr(service, "ApiServer", Raising)
    ctl = service.WebController(svc, FakeSettings(web_ui_port=4321), Notes())
    ctl.start()
    ctl.stop()


def test_port_change_moves_the_listener(tmp_path, started):
    svc, clock = make_svc(tmp_path)
    old, new = free_ports(2)
    s = FakeSettings(web_ui_port=old)
    ctl = make_ctl(svc, s, Notes(), started)
    ctl.start()
    assert listening(old)
    s.values["web_ui_port"] = new
    ctl.on_settings_changed()
    assert ctl.wait_idle(5)
    assert listening(new) and not listening(old)
    assert http_call(new, "GET", "/api/state")[0] == 200
    assert fire_alarm(svc, clock) == "ringing"


def test_password_change_takes_effect(tmp_path, started):
    svc, _ = make_svc(tmp_path)
    port = free_port()
    s = FakeSettings(web_ui_port=port)
    ctl = make_ctl(svc, s, Notes(), started)
    ctl.start()
    assert http_call(port, "GET", "/api/state", token=PW)[0] == 200
    s.values["web_ui_password"] = "a-brand-new-secret"
    ctl.on_settings_changed()
    assert ctl.wait_idle(5)
    assert http_call(port, "GET", "/api/state", token=PW)[0] == 401
    assert http_call(port, "GET", "/api/state", token="a-brand-new-secret")[0] == 200


def test_clearing_the_password_regenerates_one_on_restart(tmp_path, started):
    svc, _ = make_svc(tmp_path)
    port = free_port()
    s, notes = FakeSettings(web_ui_port=port), Notes()
    ctl = make_ctl(svc, s, notes, started)
    ctl.start()
    s.values["web_ui_password"] = ""
    ctl.on_settings_changed()
    assert ctl.wait_idle(5)
    fresh = s.get_str("web_ui_password")
    assert len(fresh) >= 12 and http_call(port, "GET", "/api/state", token=fresh)[0] == 200
    assert len(notes.messages) == 1 and fresh not in notes.messages[0]


def test_unrelated_setting_changes_do_not_restart(tmp_path, started):
    svc, _ = make_svc(tmp_path)
    port = free_port()
    s = FakeSettings(web_ui_port=port)
    ctl = make_ctl(svc, s, Notes(), started)
    ctl.start()
    server = ctl.server
    s.values["ringing_ok_action"] = "dismiss"
    s.values["auto_open_idle_minutes"] = 12
    ctl.on_settings_changed()
    assert ctl.wait_idle(5)
    assert ctl.server is server and listening(port)


def test_disabling_stops_and_enabling_starts_again(tmp_path, started):
    svc, clock = make_svc(tmp_path)
    port = free_port()
    s = FakeSettings(web_ui_port=port)
    ctl = make_ctl(svc, s, Notes(), started)
    ctl.start()
    s.values["web_ui_enabled"] = False
    ctl.on_settings_changed()
    assert ctl.wait_idle(5)
    assert ctl.server is None and not listening(port)
    s.values["port_noise"] = 1                    # changes while disabled: nothing to do
    s.values["web_ui_port"] = free_port()
    ctl.on_settings_changed()
    assert ctl.wait_idle(5) and ctl.server is None
    s.values["web_ui_enabled"] = True
    ctl.on_settings_changed()
    assert ctl.wait_idle(5)
    assert ctl.server is not None and listening(s.values["web_ui_port"])
    assert fire_alarm(svc, clock) == "ringing"


def test_a_failed_restart_leaves_the_web_ui_off_notifies_once_and_the_loop_runs(tmp_path, started, busy_port):
    svc, clock = make_svc(tmp_path)
    old = free_port()
    s, notes = FakeSettings(web_ui_port=old), Notes()
    ctl = make_ctl(svc, s, notes, started)
    ctl.start()
    s.values["web_ui_port"] = busy_port
    ctl.on_settings_changed()
    assert ctl.wait_idle(5)
    assert ctl.server is None and not listening(old)
    assert len(notes.messages) == 1 and "port %d is in use" % busy_port in notes.messages[0]
    ctl.on_settings_changed()                     # nothing changed since the failed attempt: no retry, no 2nd notice
    assert ctl.wait_idle(5) and len(notes.messages) == 1
    assert fire_alarm(svc, clock) == "ringing"
    s.values["web_ui_port"] = old                 # fixing the setting brings it back
    ctl.on_settings_changed()
    assert ctl.wait_idle(5) and ctl.server is not None and listening(old)


def test_a_restart_that_raises_is_contained(tmp_path, started, monkeypatch, logged):
    svc, clock = make_svc(tmp_path)
    s, notes = FakeSettings(web_ui_port=free_port()), Notes()
    ctl = make_ctl(svc, s, notes, started)
    ctl.start()

    def boom(*a, **k):
        raise RuntimeError("everything is on fire")

    monkeypatch.setattr(service, "_start_web", boom)
    s.values["web_ui_port"] = free_port()
    ctl.on_settings_changed()                     # must not raise, here or in the worker
    assert ctl.wait_idle(5)
    assert ctl.server is None
    assert any(level == xbmc.LOGERROR and "Traceback" in m for level, m in logged)
    assert len(notes.messages) == 1
    assert fire_alarm(svc, clock) == "ringing"


def test_on_settings_changed_returns_immediately_even_if_the_old_server_is_slow(tmp_path, monkeypatch):
    svc, _ = make_svc(tmp_path)
    release = threading.Event()

    class Slow(SpyServer):
        def stop(self):
            release.wait(2.5)                      # the old server needs at least 2 seconds to stop

    monkeypatch.setattr(service, "ApiServer", Slow)
    s = FakeSettings(web_ui_port=4321)
    ctl = service.WebController(svc, s, Notes(), stop_timeout=5.0)
    ctl.start()
    s.values["web_ui_port"] = 4322
    t0 = time.monotonic()
    ctl.on_settings_changed()
    assert time.monotonic() - t0 < 1.0             # the loop is never held up by the slow stop
    assert ctl.wait_idle(10)
    release.set()
    ctl.stop()


def test_changes_arriving_during_a_restart_are_picked_up(tmp_path, started):
    svc, _ = make_svc(tmp_path)
    s = FakeSettings(web_ui_port=free_port())
    ctl = make_ctl(svc, s, Notes(), started)
    ctl.start()
    middle, final = free_ports(2)
    s.values["web_ui_port"] = middle
    ctl.on_settings_changed()
    s.values["web_ui_port"] = final
    ctl.on_settings_changed()
    assert ctl.wait_idle(5)
    assert ctl.server.port == final and listening(final)


def test_no_restart_after_stop(tmp_path, started):
    svc, _ = make_svc(tmp_path)
    s = FakeSettings(web_ui_port=free_port())
    ctl = make_ctl(svc, s, Notes(), started)
    ctl.start()
    ctl.stop()
    s.values["web_ui_port"] = free_port()
    ctl.on_settings_changed()
    assert ctl.wait_idle(5)
    assert ctl.server is None and not listening(s.values["web_ui_port"])


def test_no_password_in_any_log_line_or_notice_across_the_whole_lifecycle(tmp_path, started, logged, busy_port):
    svc, clock = make_svc(tmp_path)
    secret_one, secret_two = "very-secret-one-xyz", "very-secret-two-xyz"
    s, notes = FakeSettings(web_ui_port=free_port(), web_ui_password=secret_one), Notes()
    ctl = make_ctl(svc, s, notes, started)
    ctl.start()
    http_call(ctl.server.port, "GET", "/api/state", token="bad-guess-xyz")
    http_call(ctl.server.port, "GET", "/api/state", token=secret_one)
    s.values["web_ui_password"] = secret_two
    ctl.on_settings_changed()
    assert ctl.wait_idle(5)
    s.values["web_ui_port"] = busy_port
    ctl.on_settings_changed()
    assert ctl.wait_idle(5)
    ctl.stop()
    text = all_text(logged, notes.messages)
    for secret in (secret_one, secret_two, "bad-guess-xyz"):
        assert secret not in text


# ---------------------------------------------------------------- Monitor hook and run()

def test_the_monitor_forwards_settings_changes_and_swallows_callback_errors():
    calls = []
    service.AlarmMonitor(object(), lambda: calls.append(1)).onSettingsChanged()
    assert calls == [1]

    def boom():
        raise RuntimeError("controller broke")

    service.AlarmMonitor(object(), boom).onSettingsChanged()
    service.AlarmMonitor(object()).onSettingsChanged()          # no callback: harmless


class SpyController:
    log = None

    def __init__(self, services, settings, notify, **kw):
        SpyController.log.append("init")

    def start_async(self):
        SpyController.log.append("start_async")

    def stop(self):
        SpyController.log.append("stop")

    def on_settings_changed(self):
        SpyController.log.append("changed")


def run_with(monkeypatch, tmp_path, build, poll):
    import xbmcvfs
    SpyController.log = log = []
    monkeypatch.setattr(xbmcvfs, "translatePath", lambda p: str(tmp_path))
    monkeypatch.setattr(service, "build", lambda data_dir: build(log))
    monkeypatch.setattr(service, "WebController", SpyController)

    class OneShot:
        def __init__(self, engine, on_settings_changed=None):
            self.cb = on_settings_changed

        def waitForAbort(self, t):
            log.append("wait")
            return len([e for e in log if e == "wait"]) > 1

    monkeypatch.setattr(service, "AlarmMonitor", OneShot)
    return log


def test_run_starts_the_web_server_after_build_and_stops_it_in_finally(monkeypatch, tmp_path):
    import types
    spy = types.SimpleNamespace(engine=None, store=types.SimpleNamespace(get=lambda: {"alarms": []}))
    spy.poll = lambda: log.append("poll")
    log = run_with(monkeypatch, tmp_path, lambda log: log.append("build") or spy, None)
    service.run()
    assert log == ["build", "init", "start_async", "wait", "poll", "wait", "stop"]


def test_run_stops_the_web_server_even_when_the_loop_raises(monkeypatch, tmp_path):
    import types

    def poll():
        raise RuntimeError("loop broke")

    spy = types.SimpleNamespace(engine=None, store=types.SimpleNamespace(get=lambda: {"alarms": []}), poll=poll)
    log = run_with(monkeypatch, tmp_path, lambda log: spy, None)
    with pytest.raises(RuntimeError):
        service.run()
    assert log[-1] == "stop"


# ---------------------------------------------------------------- the Kodi SettingsPort

class FakeAddon:
    created = 0
    store = {}
    set_result = True

    def __init__(self):
        FakeAddon.created += 1

    def getSetting(self, key):
        return FakeAddon.store.get(key, "")

    def setSettingString(self, key, value):
        if FakeAddon.set_result:
            FakeAddon.store[key] = value
        return FakeAddon.set_result

    def setSettingBool(self, key, value):
        if FakeAddon.set_result:
            FakeAddon.store[key] = "true" if value else "false"
        return FakeAddon.set_result


@pytest.fixture
def kodi_settings(monkeypatch):
    FakeAddon.created, FakeAddon.store, FakeAddon.set_result = 0, {}, True
    monkeypatch.setattr(xbmcaddon, "Addon", FakeAddon)
    return service.KodiSettings()


def test_kodi_settings_use_a_fresh_addon_object_per_call(kodi_settings):
    kodi_settings.get_str("a")
    kodi_settings.get_bool("b")
    kodi_settings.get_int("c")
    kodi_settings.set_str("d", "x")
    assert FakeAddon.created == 4


@pytest.mark.parametrize("raw,default,want", [("true", False, True), ("TRUE", False, True), ("false", True, False),
                                              ("", True, True), ("", False, False), ("garbage", True, True)])
def test_kodi_get_bool_parses_and_tolerates_garbage(kodi_settings, raw, default, want):
    FakeAddon.store["k"] = raw
    assert kodi_settings.get_bool("k", default) is want


@pytest.mark.parametrize("raw,want", [("8099", 8099), (" 42 ", 42), ("", 7), ("abc", 7), ("12.5", 7)])
def test_kodi_get_int_parses_and_tolerates_garbage(kodi_settings, raw, want):
    FakeAddon.store["k"] = raw
    assert kodi_settings.get_int("k", 7) == want


def test_kodi_get_str_and_set_str(kodi_settings):
    assert kodi_settings.get_str("k", "dflt") == "dflt"
    kodi_settings.set_str("k", "v")
    assert kodi_settings.get_str("k") == "v"


def test_kodi_set_str_failure_raises_without_the_value(kodi_settings):
    FakeAddon.set_result = False
    with pytest.raises(RuntimeError) as err:
        kodi_settings.set_str("web_ui_password", "s3cret-value")
    assert "s3cret-value" not in str(err.value)


def test_kodi_settings_getters_never_raise_when_the_addon_fails(monkeypatch):
    def boom():
        raise RuntimeError("no addon")

    monkeypatch.setattr(xbmcaddon, "Addon", boom)
    s = service.KodiSettings()
    assert s.get_bool("k", True) is True and s.get_int("k", 3) == 3 and s.get_str("k", "d") == "d"


# ---------------------------------------------------------------- the web page

def test_index_page_is_self_contained_html5():
    """No inline script, no external resources (the full CSP scan is in test_web_assets.py)."""
    with open(os.path.join(service.WEB_ROOT, "index.html"), encoding="utf-8") as fh:
        text = fh.read()
    assert text.lstrip().lower().startswith("<!doctype html>")
    assert "http://" not in text and "https://" not in text
    assert "<script>" not in text.lower()


# ---------------------------------------------------------------- review round 1

def test_a_padded_stored_password_is_stripped_and_the_server_accepts_the_stripped_value(tmp_path, started):
    svc, _ = make_svc(tmp_path)
    port = free_port()
    s = FakeSettings(web_ui_port=port, web_ui_password=" pw12345678 ")
    assert service.ensure_password(s) == "pw12345678"
    ctl = make_ctl(svc, s, Notes(), started)
    ctl.start()
    assert http_call(port, "GET", "/api/state", token="pw12345678")[0] == 200
    assert s.set_calls == []
    server = ctl.server
    ctl.on_settings_changed()                         # the padded value compares equal once stripped
    assert ctl.wait_idle(5) and ctl.server is server


def test_a_short_padded_password_is_judged_by_its_stripped_length(logged):
    service.ensure_password(FakeSettings(web_ui_password="  abcdefgh  "))
    assert not [m for level, m in logged if level == xbmc.LOGWARNING]


class EchoSettings(FakeSettings):
    """A settings store whose writes fire the change callback, like Kodi may do for a service's own write."""
    ctl = None

    def set_str(self, key, value):
        super().set_str(key, value)
        self.ctl.on_settings_changed()


@pytest.mark.parametrize("stored", ["", "   "])
def test_a_spurious_change_callback_during_password_generation_does_not_restart(tmp_path, started, stored):
    svc, _ = make_svc(tmp_path)
    port = free_port()
    s = EchoSettings(web_ui_port=port, web_ui_password=stored)
    s.ctl = ctl = make_ctl(svc, s, Notes(), started)
    ctl.start()
    assert ctl.wait_idle(5)
    server = ctl.server
    assert server is not None and len(s.set_calls) == 1
    ctl.on_settings_changed()
    assert ctl.wait_idle(5)
    assert len(s.set_calls) == 1 and ctl.server is server and listening(port)
    assert http_call(port, "GET", "/api/state", token=s.get_str("web_ui_password"))[0] == 200


def test_a_spurious_callback_during_an_async_start_does_not_restart(tmp_path, started):
    svc, _ = make_svc(tmp_path)
    port = free_port()
    s = EchoSettings(web_ui_port=port, web_ui_password="")
    s.ctl = ctl = make_ctl(svc, s, Notes(), started)
    ctl.start_async()
    assert ctl.wait_idle(5)
    assert len(s.set_calls) == 1 and ctl.server is not None and listening(port)


def test_an_unchanged_problem_is_not_announced_again_but_a_different_one_is(tmp_path, started, busy_port):
    svc, _ = make_svc(tmp_path)
    fallback = free_port()
    s, notes = FakeSettings(web_ui_port=busy_port), Notes()
    ctl = make_ctl(svc, s, notes, started)
    ctl.start()
    assert len(notes.messages) == 1 and ctl.server is None
    s.values["web_ui_password"] = "another-password"          # restart, the same port is still busy
    ctl.on_settings_changed()
    assert ctl.wait_idle(5)
    assert len(notes.messages) == 1
    s.values["web_ui_port"] = 80                              # a different problem: announced
    ctl.on_settings_changed()
    assert ctl.wait_idle(5)
    count = len(notes.messages)
    assert count >= 2 and any("80" in m for m in notes.messages)


def test_a_still_invalid_port_is_announced_once_across_restarts(tmp_path, started, monkeypatch):
    fallback = free_port()
    monkeypatch.setattr(service, "DEFAULT_WEB_PORT", fallback)
    svc, _ = make_svc(tmp_path)
    s, notes = FakeSettings(web_ui_port=80), Notes()
    ctl = make_ctl(svc, s, notes, started)
    ctl.start()
    assert len(notes.messages) == 1 and ctl.server is not None
    s.values["web_ui_password"] = "another-password"
    ctl.on_settings_changed()
    assert ctl.wait_idle(5)
    assert len(notes.messages) == 1 and http_call(fallback, "GET", "/api/state", token="another-password")[0] == 200
    s.values["web_ui_port"] = fallback                        # fixed: no problem now
    ctl.on_settings_changed()
    assert ctl.wait_idle(5)
    s.values["web_ui_port"] = 80                              # the problem comes back: announced again
    ctl.on_settings_changed()
    assert ctl.wait_idle(5)
    assert len(notes.messages) == 2


def test_a_cleared_password_is_announced_each_time_it_is_regenerated(tmp_path, started):
    svc, _ = make_svc(tmp_path)
    s, notes = FakeSettings(web_ui_port=free_port()), Notes()
    ctl = make_ctl(svc, s, notes, started)
    ctl.start()
    for expected in (1, 2):
        s.values["web_ui_password"] = ""
        ctl.on_settings_changed()
        assert ctl.wait_idle(5)
        assert len(notes.messages) == expected


def test_settings_xml_defaults_match_the_code_constants():
    import xml.etree.ElementTree as ET
    root = ET.parse(os.path.join(os.path.dirname(service.__file__), "resources", "settings.xml")).getroot()
    default = {el.get("id"): el.findtext("default") for el in root.iter("setting")}
    assert default["web_ui_enabled"] == "true"
    assert default["web_ui_port"] == str(service.DEFAULT_WEB_PORT) == "8099"
    assert default["web_ui_password"] in (None, "")
    assert default["auto_open_idle_minutes"] == "0"
    assert default["ringing_ok_action"] == "snooze" and default["ringing_back_action"] == "dismiss"
    assert (default["aod_during_music"], default["music_show_now_playing"], default["music_show_cover_art"]) == (
        "false", "true", "false")


# ---------------------------------------------------------------- the alarm loop is never held up by the start

class HungStart(SpyServer):
    gate = None

    def start(self):
        HungStart.gate.wait(10)
        super().start()


def test_start_async_returns_at_once_and_the_first_poll_fires_while_the_bind_hangs(tmp_path, monkeypatch):
    svc, clock = make_svc(tmp_path)
    HungStart.gate = threading.Event()
    monkeypatch.setattr(service, "ApiServer", HungStart)
    ctl = service.WebController(svc, FakeSettings(web_ui_port=4321), Notes(), stop_timeout=0.2)
    try:
        t0 = time.monotonic()
        ctl.start_async()
        assert fire_alarm(svc, clock) == "ringing"
        assert time.monotonic() - t0 < 1.0
        assert ctl.server is None and not ctl.wait_idle(0.1)        # the start is still pending
    finally:
        HungStart.gate.set()
        assert ctl.wait_idle(5)
        ctl.stop()


def test_stop_during_a_pending_start_halts_what_the_start_brings_up(tmp_path, monkeypatch):
    svc, _ = make_svc(tmp_path)
    HungStart.gate = threading.Event()
    monkeypatch.setattr(service, "ApiServer", HungStart)
    ctl = service.WebController(svc, FakeSettings(web_ui_port=4321), Notes(), stop_timeout=0.2)
    ctl.start_async()
    t0 = time.monotonic()
    ctl.stop()                                                      # bounded although the start is hung
    assert time.monotonic() - t0 < 1.5
    HungStart.gate.set()
    assert ctl.wait_idle(5)
    assert ctl.server is None
    assert HungStart.instances[-1].started is False                 # started late, then halted
    ctl.on_settings_changed()
    ctl.start_async()
    assert ctl.wait_idle(5) and ctl.server is None                  # closed for good


def test_start_async_brings_the_server_up_and_is_idempotent(tmp_path, started):
    svc, clock = make_svc(tmp_path)
    port = free_port()
    ctl = make_ctl(svc, FakeSettings(web_ui_port=port), Notes(), started)
    ctl.start_async()
    ctl.start_async()
    assert ctl.wait_idle(5) and listening(port)
    server = ctl.server
    ctl.start_async()
    assert ctl.wait_idle(5) and ctl.server is server
    assert fire_alarm(svc, clock) == "ringing"


# ---------------------------------------------------------------- the music options (Task 24b)

def test_the_started_server_serves_and_stores_the_music_options_through_the_settings_port(tmp_path, started):
    svc, _ = make_svc(tmp_path)
    settings = FakeSettings(web_ui_port=free_port())
    server = service.start_web(svc, settings, Notes())
    started.append(server)
    status, body = http_call(server.port, "GET", "/api/music")
    assert status == 200 and json.loads(body) == {"aod_during_music": False, "music_show_now_playing": True,
                                                  "music_show_cover_art": False}
    new = {"aod_during_music": True, "music_show_now_playing": False, "music_show_cover_art": True}
    status, body = http_call(server.port, "PUT", "/api/music", new)
    assert status == 200 and json.loads(body) == new
    assert all(settings.values[k] is v for k, v in new.items())     # the same object the web server restarts from


def test_changing_the_music_options_does_not_restart_the_web_server(tmp_path, started):
    svc, _ = make_svc(tmp_path)
    port = free_port()
    s = FakeSettings(web_ui_port=port)
    ctl = make_ctl(svc, s, Notes(), started)
    ctl.start()
    server = ctl.server
    for key in ("aod_during_music", "music_show_now_playing", "music_show_cover_art"):
        s.set_bool(key, True)
        ctl.on_settings_changed()
        assert ctl.wait_idle(5)
    assert ctl.server is server and listening(port)


def test_kodi_set_bool_stores_through_a_fresh_addon_and_never_leaks(kodi_settings):
    kodi_settings.set_bool("aod_during_music", True)
    assert FakeAddon.store["aod_during_music"] == "true" and FakeAddon.created == 1
    assert kodi_settings.get_bool("aod_during_music") is True
    kodi_settings.set_bool("aod_during_music", False)
    assert kodi_settings.get_bool("aod_during_music", True) is False


def test_kodi_set_bool_failure_raises_a_plain_error(kodi_settings):
    FakeAddon.set_result = False
    with pytest.raises(RuntimeError) as err:
        kodi_settings.set_bool("aod_during_music", True)
    assert "aod_during_music" in str(err.value)


def test_kodi_set_bool_survives_an_addon_that_cannot_be_made(monkeypatch):
    def boom():
        raise RuntimeError("no addon")

    monkeypatch.setattr(xbmcaddon, "Addon", boom)
    with pytest.raises(RuntimeError):
        service.KodiSettings().set_bool("k", True)


# ---------------------------------------------------------------- the API only gets a read-only player facade

def test_the_api_deps_carry_a_read_only_player_facade(tmp_path):
    from resources.lib.playback import Playback, PlaybackReader
    svc, clock = make_svc(tmp_path)
    deps = service.api_deps(svc, FakeSettings())
    assert type(deps.reader) is PlaybackReader and not isinstance(deps.reader, Playback)
    for name in ("take_over", "stop_alarm_sound", "stop_if_playing", "restore", "tick", "on_playback_ended", "reader"):
        assert not hasattr(deps.reader, name), name
    assert deps.reader.is_playing() is False           # the reads work, over the same port
    assert deps.engine is svc.engine and deps.store is svc.store


# ---------------------------------------------------------------- a short password is announced once (final review R2)

def test_a_short_password_gives_one_notification_without_the_password(logged):
    s, notes = FakeSettings(web_ui_password="abc12"), Notes()
    assert service.ensure_password(s, notes) == "abc12"
    assert notes.messages == ["Web UI password is short: use 8+ characters"] == [service.SHORT_PASSWORD_NOTICE]
    assert len(notes.messages[0]) <= 45
    assert "abc12" not in all_text(logged, notes.messages)
    assert [m for level, m in logged if level == xbmc.LOGWARNING]          # the log warning stays


@pytest.mark.parametrize("password", ["12345678", "a-much-longer-password"])
def test_a_password_of_eight_or_more_characters_gives_no_notification(password):
    notes = Notes()
    service.ensure_password(FakeSettings(web_ui_password=password), notes)
    assert notes.messages == []


def test_a_failing_notify_does_not_break_a_short_password():
    def boom(message):
        raise RuntimeError("no gui")

    assert service.ensure_password(FakeSettings(web_ui_password="abc12"), boom) == "abc12"


def test_the_short_password_notice_comes_once_at_web_start_and_not_at_every_restart(tmp_path, started):
    svc, _ = make_svc(tmp_path)
    s, notes = FakeSettings(web_ui_port=free_port(), web_ui_password="abc12"), Notes()
    ctl = make_ctl(svc, s, notes, started)
    ctl.start()
    assert notes.messages == [service.SHORT_PASSWORD_NOTICE]
    s.values["web_ui_port"] = free_port()                      # any settings change restarts the server
    ctl.on_settings_changed()
    assert ctl.wait_idle(5)
    assert notes.messages == [service.SHORT_PASSWORD_NOTICE]

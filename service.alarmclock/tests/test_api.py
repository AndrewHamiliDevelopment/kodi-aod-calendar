"""REST API routes (Task 19): a real ApiServer on port 0, a real ConfigStore in a temp dir and the real engine on FakeKodi."""
from __future__ import annotations

import copy
import http.client
import json
import threading
import time
from pathlib import Path
from datetime import datetime, timezone

import pytest

from resources.lib import config as config_module
from resources.lib.aod import templates
from resources.lib.api import MAX_ALARMS, ApiDeps, register_routes
from resources.lib.api_uploads import register_upload_routes
from resources.lib.media import MAX_IMAGE_BYTES, Media
from resources.lib.sounds import MAX_SOUND_BYTES, Sounds
from resources.lib.config import ConfigStore
from resources.lib.engine import AlarmEngine
from resources.lib.playback import Playback
from resources.lib.server import ApiServer, Router
from tests import blobs
from tests.fakes import FakeKodi, MemorySettings
from tests.helpers import T, make_alarm, make_cfg

PW = "s3cret-pw"
DEFAULT_WAV = str(Path(__file__).resolve().parents[1] / "resources" / "sounds" / "default_alarm.wav")
VIDEO = dict(type="video", file="/m/a.mkv", position_s=123.4, paused=True, playlist_id=1, playlist_position=2)
MONDAY_6 = T(2026, 11, 16, 6, 0, 0)


class FakeUi:
    def __init__(self):
        self.events = []

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        return lambda *args: self.events.append((name,) + args)


class MemoryTickStore:
    def load(self):
        return None

    def save(self, when):
        pass


class FakeAod:
    def __init__(self):
        self.calls = []
        self.previews = []
        self.fail = set()

    def _record(self, name):
        self.calls.append(name)
        if name in self.fail:
            raise RuntimeError("port %s failed" % name)

    def open(self):
        self._record("open")

    def close(self):
        self._record("close")

    def preview(self, aod_cfg):
        self.previews.append(aod_cfg)
        self._record("preview")

    def config_changed(self):
        self._record("config_changed")


class CountingStore(ConfigStore):
    """Counts how often a handler reaches the store (a traversal id must never get that far)."""

    def __init__(self, path):
        super().__init__(path)
        self.touches = 0

    def get(self):
        self.touches += 1
        return super().get()

    def update(self, mutator):
        self.touches += 1
        return super().update(mutator)


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class Resp:
    def __init__(self, status, headers, body):
        self.status, self.headers, self.body = status, headers, body

    @property
    def text(self):
        return self.body.decode("utf-8")

    def json(self):
        return json.loads(self.text)

    def message(self):
        return self.json()["error"]["message"]

    def code(self):
        return self.json()["error"]["code"]


NO_SETTINGS = object()


class Rig:
    def __init__(self, tmp_path, media=VIDEO, alarms=True, settings=None, calendar=None, claude=None):
        self.path = str(tmp_path / "config.json")
        self.store = CountingStore(self.path)
        self.store.load()
        if alarms:
            self.store.update(lambda c: c["alarms"].append(make_alarm()))
        self.kodi = FakeKodi(media)
        self.playback = Playback(self.kodi)
        self.ui = FakeUi()
        self.now = MONDAY_6
        self.engine = AlarmEngine(self.store.get, self.playback, self.ui, lambda s: "/s/custom.wav", "/s/default.wav",
                                  MemoryTickStore(), lambda alarm_id: None, now=lambda: self.now)
        self.aod = FakeAod()
        self.clock = Clock()
        self.settings = MemorySettings() if settings is None else (None if settings is NO_SETTINGS else settings)
        self.router = Router()
        register_routes(self.router, ApiDeps(self.store, self.engine, self.aod, self.playback, clock=self.clock,
                                             now=lambda: self.now, settings=self.settings, calendar=calendar,
                                             claude=claude))
        register_upload_routes(self.router, Sounds(str(tmp_path / "data"), DEFAULT_WAV), Media(str(tmp_path / "data")))
        self.server = ApiServer(host="127.0.0.1", port=0, password=PW, web_root=str(tmp_path), builtin_root=str(tmp_path),
                                router=self.router, poll_interval=0.01)
        self.server.start()

    def request(self, method, path, body=None, auth=True, raw=None, headers=None):
        hdrs = dict(headers or {})
        data = raw
        if body is not None:
            data = json.dumps(body).encode()
            hdrs["Content-Type"] = "application/json"
        if raw is not None:
            hdrs.setdefault("Content-Type", "application/json")  # a raw body is a (bad) JSON one unless told otherwise
        if data is None and method in ("POST", "PUT"):
            data = b""
        if auth:
            hdrs["Authorization"] = "Bearer " + PW
        conn = http.client.HTTPConnection("127.0.0.1", self.server.port, timeout=5)
        try:
            conn.request(method, path, body=data, headers=hdrs)
            r = conn.getresponse()
            return Resp(r.status, r.msg, r.read())
        finally:
            conn.close()

    def get(self, path, **kw):
        return self.request("GET", path, **kw)

    def post(self, path, body=None, **kw):
        return self.request("POST", path, body=body if body is not None else {}, **kw)

    def put(self, path, body, **kw):
        return self.request("PUT", path, body=body, **kw)

    def delete(self, path, **kw):
        return self.request("DELETE", path, **kw)

    def alarms(self):
        return self.store.get()["alarms"]


@pytest.fixture
def rig(tmp_path):
    before = set(threading.enumerate())
    r = Rig(tmp_path)
    yield r
    r.server.stop()
    deadline = time.time() + 3
    while time.time() < deadline:
        leaked = [t for t in threading.enumerate() if t not in before and t.is_alive()]
        if not leaked:
            break
        time.sleep(0.02)
    assert not leaked, "leaked threads: %r" % leaked


def aod_cfg(mode="digital", **over):
    cfg = copy.deepcopy(make_cfg()["aod"])
    cfg["mode"] = mode
    cfg.update(over)
    return cfg


# ---------------------------------------------------------------- auth

def test_every_route_requires_auth(rig):
    assert rig.router.routes
    for method, pattern, auth, _ in rig.router.routes:
        assert auth, (method, pattern)
        path = pattern.replace("{id}", "a1")
        r = rig.request(method, path, body={} if method in ("POST", "PUT") else None, auth=False)
        assert r.status == 401, (method, pattern, r.status)


def test_register_routes_twice_on_one_router_is_an_error(rig):
    with pytest.raises(ValueError):
        register_routes(rig.router, ApiDeps(rig.store, rig.engine, rig.aod, rig.playback))


# ---------------------------------------------------------------- alarms

def test_alarm_crud_round_trip(rig):
    created = rig.post("/api/alarms", {"time": "06:45", "days": [1, 2]})
    assert created.status == 201
    alarm = created.json()
    assert created.headers["Location"] == "/api/alarms/" + alarm["id"]
    assert alarm["time"] == "06:45" and alarm["days"] == [1, 2]
    assert [a["id"] for a in rig.get("/api/alarms").json()] == ["a1", alarm["id"]]
    assert rig.alarms()[1] == alarm

    changed = dict(alarm, time="07:15")
    r = rig.put("/api/alarms/" + alarm["id"], changed)
    assert r.status == 200 and r.json()["time"] == "07:15"
    assert rig.alarms()[1]["time"] == "07:15"

    r = rig.delete("/api/alarms/" + alarm["id"])
    assert r.status == 204 and r.body == b""
    assert [a["id"] for a in rig.alarms()] == ["a1"]
    again = rig.delete("/api/alarms/" + alarm["id"])
    assert again.status == 404 and again.code() == "not_found"
    assert rig.put("/api/alarms/" + alarm["id"], changed).status == 404


def test_create_alarm_fills_defaults(rig):
    alarm = rig.post("/api/alarms", {"time": "06:30", "days": [1]}).json()
    assert alarm["snooze_minutes"] == 9 and alarm["max_snoozes"] == 3 and alarm["enabled"] is True
    assert alarm["volume"] == {"start": 20, "end": 80, "ramp_seconds": 60} and alarm["sound"] == {"type": "default"}
    assert alarm["id"]


def test_create_generates_the_id_and_rejects_a_client_id(rig):
    r = rig.post("/api/alarms", {"id": "mine", "time": "06:30", "days": [1]})
    assert r.status == 422 and r.code() == "invalid" and "id" in r.message()
    assert [a["id"] for a in rig.alarms()] == ["a1"]
    first = rig.post("/api/alarms", {"time": "06:30", "days": [1]}).json()["id"]
    second = rig.post("/api/alarms", {"time": "06:30", "days": [1]}).json()["id"]
    assert first != second


def test_put_replaces_the_alarm_and_checks_the_body_id(rig):
    r = rig.put("/api/alarms/a1", {"time": "09:00", "days": [6], "label": "Weekend"})
    assert r.status == 200
    alarm = r.json()
    assert alarm["id"] == "a1" and alarm["label"] == "Weekend" and alarm["days"] == [6]
    assert alarm["snooze_minutes"] == 9  # replaced: omitted fields fall back to the defaults
    bad = rig.put("/api/alarms/a1", {"id": "other", "time": "09:00", "days": [6]})
    assert bad.status == 422 and "id" in bad.message()
    ok = rig.put("/api/alarms/a1", {"id": "a1", "time": "09:30", "days": [6]})
    assert ok.status == 200 and rig.alarms()[0]["time"] == "09:30"


def test_invalid_alarm_is_422_with_field_path(rig):
    r = rig.post("/api/alarms", {"time": "25:00", "days": [1]})
    assert r.status == 422 and r.code() == "invalid"
    assert "alarms[1].time" in r.message()
    assert len(rig.alarms()) == 1
    r = rig.put("/api/alarms/a1", {"time": "06:00", "days": [9]})
    assert r.status == 422 and "alarms[0].days" in r.message()
    assert rig.alarms()[0]["days"] == [1, 2, 3, 4, 5]


@pytest.mark.parametrize("body", [
    {"time": "06:30", "days": [1], "color": "red"},
    {"time": "06:30", "days": [1], "volume": {"start": 1, "end": 2, "ramp_seconds": 3, "loud": True}},
    {"time": "06:30", "days": [1], "sound": {"type": "default", "file": "x"}},
])
def test_unknown_alarm_fields_are_rejected(rig, body):
    assert rig.post("/api/alarms", body).status == 422
    assert rig.put("/api/alarms/a1", body).status == 422
    assert len(rig.alarms()) == 1 and rig.alarms()[0]["time"] == "06:30"


def test_unknown_field_message_is_clipped(rig):
    r = rig.post("/api/alarms", {"time": "06:30", "days": [1], "x" * 5000: 1})
    assert r.status == 422 and len(r.message()) <= 200


@pytest.mark.parametrize("raw", [b"[]", b"[1]", b"7", b'"x"', b"null", b"{", b""])
def test_bodies_must_be_json_objects(rig, raw):
    for method, path in (("POST", "/api/alarms"), ("PUT", "/api/alarms/a1"), ("PUT", "/api/aod"), ("PUT", "/api/playback"),
                         ("POST", "/api/aod/preview"), ("POST", "/api/aod/expand"), ("POST", "/api/aod/controls")):
        r = rig.request(method, path, raw=raw)
        assert r.status == 400 and r.code() == "bad_json", (method, path, raw, r.status)


def test_alarm_cap(rig):
    def fill(cfg):
        cfg["alarms"] = [make_alarm(id="x%d" % i) for i in range(MAX_ALARMS)]

    rig.store.update(fill)
    r = rig.post("/api/alarms", {"time": "06:30", "days": [1]})
    assert r.status == 422 and r.code() == "invalid" and str(MAX_ALARMS) in r.message()
    assert len(rig.alarms()) == MAX_ALARMS
    assert rig.put("/api/alarms/x0", {"time": "06:31", "days": [1]}).status == 200  # updates are not creates
    assert rig.delete("/api/alarms/x1").status == 204
    assert rig.post("/api/alarms", {"time": "06:30", "days": [1]}).status == 201


@pytest.mark.parametrize("path", ["/api/alarms/..%2fetc", "/api/alarms/%2e%2e", "/api/alarms/a%2F1", "/api/alarms/%2e",
                                  "/api/alarms/..%2fx/test", "/api/alarms/a%00b"])
def test_traversal_ids_never_reach_the_api(rig, path):
    before = rig.store.touches
    for method in ("GET", "PUT", "DELETE", "POST"):
        r = rig.request(method, path, body={"time": "06:00", "days": [1]} if method in ("PUT", "POST") else None)
        assert r.status in (404, 405), (method, path, r.status)
    assert rig.store.touches == before
    assert [a["id"] for a in rig.alarms()] == ["a1"]


def test_concurrent_writers_leave_the_config_valid_and_complete(rig):
    errors = []

    def add(i):
        try:
            r = rig.post("/api/alarms", {"time": "06:%02d" % i, "days": [1], "label": "n%d" % i})
            assert r.status == 201, r.text
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    def put_aod():
        try:
            assert rig.put("/api/aod", aod_cfg("analog")).status == 200
            assert rig.put("/api/playback", {"grace_minutes": 7}).status == 200
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=add, args=(i,)) for i in range(8)] + [threading.Thread(target=put_aod) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(20)
    assert not errors
    with open(rig.path, encoding="utf-8") as fh:
        on_disk = config_module.validate(json.load(fh))
    assert on_disk == rig.store.get()
    assert sorted(a["label"] for a in on_disk["alarms"] if a["label"].startswith("n")) == ["n%d" % i for i in range(8)]
    assert on_disk["playback"]["grace_minutes"] == 7


# ---------------------------------------------------------------- test alarm and ringing

def test_test_endpoint_fires_once_then_rate_limits(rig):
    r = rig.post("/api/alarms/a1/test")
    assert r.status == 202 and r.json() == {"ok": True}
    assert rig.engine.status()["state"] == "ringing" and rig.engine.status()["alarm_id"] == "a1"
    assert rig.kodi.mutating_calls  # the take-over went through Playback
    assert rig.engine.dismiss()
    again = rig.post("/api/alarms/a1/test")
    assert again.status == 429 and again.code() == "rate_limited"
    assert 1 <= int(again.headers["Retry-After"]) <= 5
    assert rig.engine.status()["state"] == "idle"
    rig.clock.now += 4.9
    assert rig.post("/api/alarms/a1/test").status == 429
    rig.clock.now += 0.2
    assert rig.post("/api/alarms/a1/test").status == 202
    assert rig.engine.status()["state"] == "ringing"


def test_test_rate_limit_is_per_alarm(rig):
    rig.store.update(lambda c: c["alarms"].append(make_alarm(id="a2")))
    assert rig.post("/api/alarms/a1/test").status == 202
    assert rig.engine.dismiss()
    assert rig.post("/api/alarms/a2/test").status == 202


def test_test_endpoint_unknown_id_404(rig):
    r = rig.post("/api/alarms/nope/test")
    assert r.status == 404 and r.code() == "not_found"
    assert rig.kodi.mutating_calls == []
    assert rig.post("/api/alarms/a1/test").status == 202  # the 404 did not use up any budget


def test_test_endpoint_while_ringing_is_409(rig):
    assert rig.post("/api/alarms/a1/test").status == 202
    rig.store.update(lambda c: c["alarms"].append(make_alarm(id="a2")))
    r = rig.post("/api/alarms/a2/test")
    assert r.status == 409 and r.code() == "already_ringing"
    assert rig.engine.status()["alarm_id"] == "a1"


def test_test_does_not_arm_the_one_shot_cleanup(tmp_path):
    r = Rig(tmp_path, alarms=False)
    try:
        r.store.update(lambda c: c["alarms"].append(make_alarm(one_shot_date="2026-11-20", days=[])))
        done = []
        r.engine._on_one_shot_done = done.append
        assert r.post("/api/alarms/a1/test").status == 202
        assert r.post("/api/alarm/dismiss").status == 200
        assert done == []
    finally:
        r.server.stop()


def test_snooze_dismiss_409_when_idle(rig):
    for path in ("/api/alarm/snooze", "/api/alarm/dismiss"):
        r = rig.post(path)
        assert r.status == 409 and r.code() == "not_ringing"
    assert rig.kodi.mutating_calls == []


def test_snooze_and_dismiss_act_through_the_engine(rig):
    assert rig.post("/api/alarms/a1/test").status == 202
    assert rig.post("/api/alarm/snooze").json() == {"ok": True}
    status = rig.engine.status()
    assert status["state"] == "snoozed" and status["snoozes_used"] == 1
    assert rig.post("/api/alarm/snooze").status == 409           # a snooze while snoozed is refused as before
    rig.now = T(2026, 11, 16, 6, 10)
    rig.engine.tick()
    assert rig.engine.status()["state"] == "ringing"
    assert rig.post("/api/alarm/dismiss").json() == {"ok": True}
    assert rig.engine.status()["state"] == "idle"


def test_dismiss_cancels_a_snoozed_alarm_with_no_player_calls(rig):
    assert rig.post("/api/alarms/a1/test").status == 202
    assert rig.post("/api/alarm/snooze").status == 200
    assert rig.engine.status()["state"] == "snoozed"
    calls_before = len(rig.kodi.calls)
    r = rig.post("/api/alarm/dismiss")
    assert r.status == 200 and r.json() == {"ok": True}
    assert rig.engine.status()["state"] == "idle" and rig.engine.status()["snoozes_used"] == 0
    assert rig.kodi.calls[calls_before:] == []                   # playback was already restored when it snoozed
    again = rig.post("/api/alarm/dismiss")
    assert again.status == 409 and again.code() == "not_ringing"
    assert rig.post("/api/alarm/snooze").status == 409


def test_deleting_a_ringing_alarm_is_cancelled_by_the_engine(rig):
    assert rig.post("/api/alarms/a1/test").status == 202
    calls_before = len(rig.kodi.calls)
    assert rig.delete("/api/alarms/a1").status == 204
    assert len(rig.kodi.calls) == calls_before  # the API itself never touched the player
    assert rig.engine.status()["state"] == "ringing"
    rig.engine.tick()  # the engine notices that its alarm vanished and cancels through its own path
    assert rig.engine.status()["state"] == "idle"
    assert any(e[0] == "show_idle" for e in rig.ui.events)
    assert len(rig.kodi.calls) > calls_before


# ---------------------------------------------------------------- state

def test_state_shape(rig):
    s = rig.get("/api/state").json()
    assert set(s) == {"config", "next_alarm", "ringing", "playing", "config_error", "using_last_good"}
    expected = rig.store.get()
    del expected["claude_bridge"]["token"]                      # write-only: never part of a response
    assert s["config"] == expected and "token" not in s["config"]["claude_bridge"]
    assert s["next_alarm"] == {"id": "a1", "fire_at": "2026-11-16T06:30:00"}
    assert s["ringing"]["state"] == "idle" and s["config_error"] is None and s["using_last_good"] is False


def test_state_never_contains_the_claude_bridge_token_but_shows_the_rest_of_the_section(rig):
    token = "TOK-state-0123456789"
    rig.store.update(lambda c: c.__setitem__("claude_bridge", {
        "enabled": True, "url": "http://192.168.1.20:8787", "token": token, "poll_seconds": 5, "stale_after_seconds": 30}))
    r = rig.get("/api/state")
    assert token not in r.text
    assert r.json()["config"]["claude_bridge"] == {
        "enabled": True, "url": "http://192.168.1.20:8787", "poll_seconds": 5, "stale_after_seconds": 30}
    assert rig.store.get()["claude_bridge"]["token"] == token                                   # the store keeps it
    for path in ("/api/aod", "/api/alarms", "/api/playback", "/api/music"):
        assert token not in rig.get(path).text


def test_state_without_enabled_alarms_has_null_next_alarm(rig):
    rig.store.update(lambda c: c["alarms"].clear())
    assert rig.get("/api/state").json()["next_alarm"] is None


def test_state_never_contains_the_password(rig):
    for path in ("/api/state", "/api/alarms", "/api/aod", "/api/playback"):
        assert PW not in rig.get(path).text
    state = rig.get("/api/state").json()

    def keys(node):
        if isinstance(node, dict):
            for k, v in node.items():
                yield k
                yield from keys(v)
        elif isinstance(node, list):
            for v in node:
                yield from keys(v)

    assert not [k for k in keys(state) if any(w in k.lower() for w in ("password", "secret", "token", "pw"))]


def test_state_reports_playing_flag(rig):
    assert rig.get("/api/state").json()["playing"] is True
    rig.kodi.now_playing = None
    assert rig.get("/api/state").json()["playing"] is False and rig.kodi.mutating_calls == []


def test_state_survives_a_failing_player_read(rig):
    rig.kodi.fail_rpc.add("Player.GetActivePlayers")
    r = rig.get("/api/state")
    assert r.status == 200 and r.json()["playing"] is None
    assert rig.get("/api/state").json()["playing"] is None
    rig.kodi.fail_rpc.clear()
    assert rig.get("/api/state").json()["playing"] is True


def test_state_shows_a_corrupt_config(tmp_path):
    (tmp_path / "config.json").write_text("{not json")
    r = Rig(tmp_path, alarms=False)
    try:
        s = r.get("/api/state").json()
        assert s["config_error"] and s["using_last_good"] is False and s["config"]["alarms"] == []
    finally:
        r.server.stop()


def test_state_shows_last_good_fallback(tmp_path):
    first = ConfigStore(str(tmp_path / "config.json"))
    first.load()
    first.update(lambda c: c["alarms"].append(make_alarm(id="keep")))
    (tmp_path / "config.json").write_text("{broken")
    r = Rig(tmp_path, alarms=False)
    try:
        s = r.get("/api/state").json()
        assert s["config_error"] and s["using_last_good"] is True
        assert [a["id"] for a in s["config"]["alarms"]] == ["keep"]
    finally:
        r.server.stop()


# ---------------------------------------------------------------- aod

def test_get_aod_returns_the_stored_section(rig):
    assert rig.get("/api/aod").json() == rig.store.get()["aod"]


def test_put_aod_saves_and_notifies(rig):
    draft = aod_cfg("analog")
    draft["analog"]["face"] = "bold"
    r = rig.put("/api/aod", draft)
    assert r.status == 200 and r.json() == draft
    assert rig.store.get()["aod"] == draft
    assert rig.aod.calls == ["preview", "config_changed"] and rig.aod.previews == [None]


def test_put_aod_invalid_is_422_with_path_and_does_not_notify(rig):
    before = rig.store.get()
    draft = aod_cfg()
    draft["digital"]["color"] = "red"
    r = rig.put("/api/aod", draft)
    assert r.status == 422 and r.code() == "invalid" and "aod.digital.color" in r.message()
    assert rig.store.get() == before and rig.aod.calls == []
    draft = aod_cfg("custom")
    draft["custom"]["template"] = "x" * 5000
    r = rig.put("/api/aod", draft)
    assert r.status == 422 and len(r.message()) <= 200 and "aod.custom.template" in r.message()


def test_aod_routes_accept_larger_bodies_others_do_not(rig):
    limits = {(m, p): mb for m, p, _, mb in rig.router.routes}
    uploads = {("PUT", "/api/sounds/{filename}"): MAX_SOUND_BYTES, ("PUT", "/api/media/{filename}"): MAX_IMAGE_BYTES}
    for (method, pattern), max_body in limits.items():
        expected = uploads.get((method, pattern), 262144 if pattern.startswith("/api/aod") else 65536)
        assert max_body == expected, (method, pattern)
    layers = [{"id": "t%d" % i, "type": "text", "x": 0, "y": 0, "w": 100, "h": 50, "opacity": 1.0, "text": "x" * 4000,
               "size": 45, "color": "#FFFFFF", "align": "left"} for i in range(20)]
    draft = aod_cfg("custom")
    draft["custom"].update(template="freeform", layers=layers)
    assert len(json.dumps(draft)) > 65536
    assert rig.put("/api/aod", draft).status == 200
    big = rig.post("/api/alarms", {"time": "06:30", "days": [1], "label": "x" * 70000})
    assert big.status == 413


def test_open_and_close_call_the_port(rig):
    assert rig.post("/api/aod/open").json() == {"ok": True}
    assert rig.post("/api/aod/close").json() == {"ok": True}
    assert rig.aod.calls == ["open", "close"]


def test_preview_does_not_save(rig):
    draft = aod_cfg("analog")
    draft["analog"]["face"] = "minimal"
    before = rig.store.get()
    r = rig.post("/api/aod/preview", {"aod": draft})
    assert r.status == 200 and r.json() == {"ok": True}
    assert rig.store.get() == before and rig.store.get()["aod"] != draft
    assert rig.aod.previews == [draft] and rig.aod.calls == ["preview"]


def test_preview_is_validated_and_normalised(rig):
    r = rig.post("/api/aod/preview", {"aod": {"mode": "digital", "digital": {"color": "#abcdef"}}})
    assert r.status == 200
    assert rig.aod.previews[0]["digital"]["color"] == "#ABCDEF" and rig.aod.previews[0]["analog"]["face"] == "classic"
    bad = rig.post("/api/aod/preview", {"aod": {"mode": "sideways"}})
    assert bad.status == 422 and "aod.mode" in bad.message()
    assert len(rig.aod.previews) == 1


def test_preview_null_clears(rig):
    assert rig.post("/api/aod/preview", {"aod": None}).status == 200
    assert rig.aod.previews == [None]


@pytest.mark.parametrize("body", [{"aod": 5}, {"aod": "x"}, {"aod": []}, {"aod": True}, {}, {"aod": None, "extra": 1}])
def test_preview_rejects_other_shapes(rig, body):
    assert rig.post("/api/aod/preview", body).status == 422
    assert rig.aod.previews == []


def test_controls_endpoint_plans_digital_and_custom_modes(rig):
    r = rig.post("/api/aod/controls", {"aod": aod_cfg(), "now": "2026-11-16T06:30:05"}).json()
    assert [c["texture"] for c in r["controls"][:5]] == ["/builtin/digits/thin/%s.png" % n
                                                          for n in ("0", "6", "colon", "3", "0")]
    assert r["layers"] and r["layers"][0]["type"] == "time"
    assert {"kind", "x", "y", "w", "h", "texture", "text", "font", "color", "align", "opacity"} <= set(r["controls"][0])
    labels = [c["text"] for c in r["controls"] if c["kind"] == "label"]
    assert "Monday, 16 November" in labels and "Alarm Mon 06:30" not in labels  # next alarm is after now
    custom = aod_cfg("custom")
    custom["custom"].update(template="image_clock", params={"image": "pic_1"})
    c = rig.post("/api/aod/controls", {"aod": custom, "now": "2026-11-16T06:30:05"}).json()
    assert "/api/media/pic_1" in [x["texture"] for x in c["controls"]]
    assert c["layers"] == templates.expand("image_clock", {"image": "pic_1"})
    assert rig.post("/api/aod/controls", {"aod": aod_cfg("analog")}).status == 400
    r = rig.post("/api/aod/controls", {"aod": aod_cfg("calendar")})
    assert r.status == 400 and r.code() == "unsupported_mode"


def test_controls_digital_uses_the_stored_next_alarm_and_snooze(rig):
    cfg = aod_cfg()
    cfg["digital"]["show_date"] = False
    r = rig.post("/api/aod/controls", {"aod": cfg, "now": "2026-11-16T05:00:00"}).json()
    assert "Alarm Mon 06:30" in [c["text"] for c in r["controls"] if c["kind"] == "label"]
    assert rig.post("/api/alarms/a1/test").status == 202
    assert rig.post("/api/alarm/snooze").status == 200
    r = rig.post("/api/aod/controls", {"aod": cfg, "now": "2026-11-16T06:01:00"}).json()
    assert "Snoozed until 06:09" in [c["text"] for c in r["controls"] if c["kind"] == "label"]


def test_controls_media_resolution_rules(rig):
    custom = aod_cfg("custom")
    layers = [{"id": "m%d" % i, "type": "image", "x": 0, "y": 0, "w": 100, "h": 100, "opacity": 1.0, "src": src, "fit": "fit"}
              for i, src in enumerate(["builtin:digits/thin/1", "good_id-7", "builtin:../x", "builtin:/etc/passwd",
                                       "builtin:a\\b", "bad id", "../x", "x" * 65, "builtin:a:b"])]
    custom["custom"].update(template="freeform", layers=layers)
    r = rig.post("/api/aod/controls", {"aod": custom})
    assert r.status == 200
    assert [c["texture"] for c in r.json()["controls"]] == ["/builtin/digits/thin/1.png", "/api/media/good_id-7"]


def test_controls_validation(rig):
    assert rig.post("/api/aod/controls", {"aod": aod_cfg(), "now": "yesterday"}).status == 422
    assert rig.post("/api/aod/controls", {"aod": aod_cfg(), "now": 5}).status == 422
    assert rig.post("/api/aod/controls", {"now": "2026-11-16T06:30:05"}).status == 422
    assert rig.post("/api/aod/controls", {"aod": {"mode": "nope"}}).status == 422
    stale = aod_cfg("custom")
    stale["custom"].update(template="clock", params={"nonsense": 1})
    r = rig.post("/api/aod/controls", {"aod": stale})
    assert r.status == 422 and "nonsense" in r.message()
    assert rig.post("/api/aod/controls", {"aod": aod_cfg()}).status == 200  # `now` is optional


def test_expand_and_templates(rig):
    r = rig.post("/api/aod/expand", {"template": "clock", "params": {}})
    assert r.status == 200 and r.json()["layers"] == templates.expand("clock", {})
    assert rig.post("/api/aod/expand", {"template": "clock"}).status == 200
    assert len(rig.get("/api/aod/templates").json()) == 6
    assert rig.get("/api/aod/templates").json() == templates.describe()
    for body in ({"template": "nope", "params": {}}, {"template": "clock", "params": {"zzz": 1}},
                 {"template": "clock", "params": []}, {"template": 5, "params": {}}, {"params": {}}):
        assert rig.post("/api/aod/expand", body).status == 422, body
    assert len(rig.post("/api/aod/expand", {"template": "q" * 5000, "params": {}}).message()) <= 200


# ---------------------------------------------------------------- playback options

def test_playback_get_and_put(rig):
    assert rig.get("/api/playback").json() == rig.store.get()["playback"]
    new = dict(rig.store.get()["playback"], grace_minutes=11, override_mute=False)
    r = rig.put("/api/playback", new)
    assert r.status == 200 and r.json() == new and rig.store.get()["playback"] == new
    bad = rig.put("/api/playback", dict(new, grace_minutes=-1))
    assert bad.status == 422 and "playback.grace_minutes" in bad.message()
    assert rig.store.get()["playback"] == new
    assert rig.put("/api/playback", dict(new, volume=3)).status == 422


# ---------------------------------------------------------------- spec section 2: zero player calls

# Every route must be listed here (a minimal valid body and the status it answers on a fresh rig) or in NO_BODY.
# A route added by a later task that is in neither fails `test_every_route_is_listed` with its name.
BODIES = {
    ("POST", "/api/alarms"): ({"time": "06:30", "days": [1]}, 201),
    ("PUT", "/api/alarms/{id}"): ({"time": "06:31", "days": [1]}, 200),
    ("PUT", "/api/aod"): (aod_cfg(), 200),
    ("POST", "/api/aod/preview"): ({"aod": aod_cfg()}, 200),
    ("POST", "/api/aod/expand"): ({"template": "clock", "params": {}}, 200),
    ("POST", "/api/aod/controls"): ({"aod": aod_cfg()}, 200),
    ("PUT", "/api/playback"): (make_cfg()["playback"], 200),
    ("PUT", "/api/claude-bridge"): ({"poll_seconds": 5}, 200),
    ("PUT", "/api/music"): ({"aod_during_music": True, "music_show_now_playing": True,
                             "music_show_cover_art": False}, 200),
    ("PATCH", "/api/sounds/{id}"): ({"name": "x"}, 409),             # the default sound cannot be renamed
}
# Upload routes take a raw body: (bytes, Content-Type, status on a fresh rig).
RAW = {
    ("PUT", "/api/sounds/{filename}"): (blobs.wav(), "audio/wav", 201),
    ("PUT", "/api/media/{filename}"): (blobs.png(), "image/png", 201),
}
NO_BODY = {
    ("GET", "/api/state"): 200,
    ("GET", "/api/alarms"): 200,
    ("DELETE", "/api/alarms/{id}"): 204,
    ("POST", "/api/alarm/snooze"): 409,      # idle: nothing is ringing
    ("POST", "/api/alarm/dismiss"): 409,
    ("GET", "/api/aod"): 200,
    ("POST", "/api/aod/open"): 200,
    ("POST", "/api/aod/close"): 200,
    ("GET", "/api/aod/templates"): 200,
    ("GET", "/api/playback"): 200,
    ("GET", "/api/music"): 200,
    ("GET", "/api/claude-bridge"): 200,
    ("POST", "/api/claude-bridge/test"): 503,                        # this rig has no Claude poller (see test_api_claude_bridge)
    ("GET", "/api/calendar/status"): 503,                            # this rig has no calendar poller (see test_api_calendar)
    ("POST", "/api/calendar/refresh"): 503,
    ("POST", "/api/calendar/feeds/{id}/refresh"): 503,
    ("GET", "/api/sounds"): 200,
    ("GET", "/api/sounds/{id}/file"): 200,                           # the bundled default sound
    ("DELETE", "/api/sounds/{id}"): 409,                             # the default sound cannot be deleted
    ("GET", "/api/media"): 200,
    ("GET", "/api/media/{id}"): 404,
    ("DELETE", "/api/media/{id}"): 404,
}
PLAYER_ROUTES = {("POST", "/api/alarms/{id}/test")}  # the only route that may take over the player (a test alarm)


def route_keys(rig):
    return {(m, p) for m, p, _, _ in rig.router.routes}


def test_every_route_is_listed(rig):
    listed = set(BODIES) | set(NO_BODY) | set(RAW) | PLAYER_ROUTES
    unlisted = sorted(route_keys(rig) - listed)
    assert not unlisted, "add these routes to BODIES or NO_BODY in tests/test_api.py: %r" % (unlisted,)
    assert not sorted(listed - route_keys(rig)), "the tables name routes that do not exist"
    assert not (set(BODIES) | set(NO_BODY) | set(RAW)) & PLAYER_ROUTES


def fill(pattern):
    """A concrete path: sound routes use the built-in `default` id, everything else the alarm `a1`."""
    sounds = pattern.startswith("/api/sounds")
    ext = "a.wav" if sounds else "a.png"
    return pattern.replace("{id}", "default" if sounds else "a1").replace("{filename}", ext)


def exercise_all_routes(rig):
    calls = [(k, v[0], v[1]) for k, v in BODIES.items()] + [(k, None, v) for k, v in NO_BODY.items()]
    calls.sort(key=lambda c: c[0][0] == "DELETE")  # deletes last, so the other routes find alarm a1
    for (method, pattern), body, expected in calls:
        r = rig.request(method, fill(pattern), body=body)
        assert r.status == expected, (method, pattern, r.status, r.text)
    for (method, pattern), (data, ctype, expected) in RAW.items():
        r = rig.request(method, fill(pattern), raw=data, headers={"Content-Type": ctype})
        assert r.status == expected, (method, pattern, r.status, r.text)


# The upload routes that only do real work on an existing file: exercised on their SUCCESS path with a real upload.
# Every key must be a registered route (checked below), so a rename or removal fails closed.
SUCCESS_PATHS = {
    ("PATCH", "/api/sounds/{id}"): 200, ("GET", "/api/sounds/{id}/file"): 200, ("DELETE", "/api/sounds/{id}"): 204,
    ("GET", "/api/media/{id}"): 200, ("DELETE", "/api/media/{id}"): 204,
}


def exercise_upload_success_paths(rig):
    assert set(SUCCESS_PATHS) <= route_keys(rig)
    sound = rig.request("PUT", "/api/sounds/mine.wav", raw=blobs.wav(), headers={"Content-Type": "audio/wav"})
    image = rig.request("PUT", "/api/media/mine.png", raw=blobs.png(), headers={"Content-Type": "image/png"})
    assert (sound.status, image.status) == (201, 201)
    ids = {"/api/sounds": sound.json()["id"], "/api/media": image.json()["id"]}
    for (method, pattern), expected in sorted(SUCCESS_PATHS.items(), key=lambda kv: kv[0][0] == "DELETE"):
        path = pattern.replace("{id}", ids["/api/sounds" if pattern.startswith("/api/sounds") else "/api/media"])
        r = rig.request(method, path, body={"name": "renamed"} if method == "PATCH" else None)
        assert r.status == expected, (method, pattern, r.status, r.text)


def test_every_non_test_route_makes_zero_player_calls(rig):
    test_every_route_is_listed(rig)
    exercise_all_routes(rig)
    exercise_upload_success_paths(rig)
    assert rig.kodi.mutating_calls == []
    assert [c for c in rig.kodi.calls if c[0] != "Player.GetActivePlayers"] == []


def test_zero_player_calls_with_media_playing(rig):
    rig.kodi.start_playing(VIDEO)
    rig.get("/api/state")
    exercise_all_routes(rig)
    exercise_upload_success_paths(rig)
    assert rig.kodi.mutating_calls == []


def test_the_api_adds_no_player_calls_to_a_ringing_alarm(tmp_path):
    """snooze/dismiss/PUT while ringing: the only player calls are the engine's own restore path."""
    def ringing(name):
        (tmp_path / name).mkdir()
        r = Rig(tmp_path / name)
        assert r.engine.fire_test("a1")
        return r

    api, ref = ringing("api"), ringing("ref")
    try:
        assert api.kodi.calls == ref.kodi.calls
        before = len(api.kodi.calls)
        assert api.put("/api/alarms/a1", {"time": "06:40", "days": [2], "label": "edited"}).status == 200
        assert api.get("/api/state").status == 200
        assert len(api.kodi.calls) == before + 1  # only the state route's read-only GetActivePlayers
        assert api.kodi.calls[-1][0] == "Player.GetActivePlayers"
        ref.kodi.calls.append(api.kodi.calls[-1])
        assert api.post("/api/alarm/snooze").status == 200 and ref.engine.snooze()
        assert api.kodi.calls == ref.kodi.calls and api.engine.status()["state"] == "snoozed"
        api.now = ref.now = T(2026, 11, 16, 6, 10)
        api.engine.tick()
        ref.engine.tick()
        assert api.engine.status()["state"] == "ringing"
        assert api.post("/api/alarm/dismiss").status == 200 and ref.engine.dismiss()
        assert api.kodi.calls == ref.kodi.calls and api.engine.status()["state"] == "idle"
    finally:
        api.server.stop()
        ref.server.stop()


def test_opening_closing_aod_and_saving_config_make_zero_player_calls(rig):
    rig.post("/api/aod/open")
    rig.put("/api/aod", aod_cfg("analog"))
    rig.post("/api/aod/preview", {"aod": aod_cfg()})
    rig.put("/api/playback", make_cfg()["playback"])
    rig.post("/api/aod/close")
    assert rig.kodi.mutating_calls == []


def test_the_test_route_is_the_only_player_route(rig):
    assert rig.post("/api/alarms/a1/test").status == 202
    assert rig.kodi.mutating_calls  # through the engine and Playback, like a scheduled alarm


def test_api_module_has_no_kodi_imports():
    from pathlib import Path
    import resources.lib.api as api_module
    src = Path(api_module.__file__).read_text(encoding="utf-8")
    assert "xbmc" not in src


# ---------------------------------------------------------------- hardening (review round 1)

NUMERIC_BOUNDS = [("snooze_minutes", 180), ("max_snoozes", 20), ("auto_stop_minutes", 720)]


@pytest.mark.parametrize("field,top", NUMERIC_BOUNDS)
def test_api_enforces_the_numeric_bounds(rig, field, top):
    ok = rig.post("/api/alarms", {"time": "06:30", "days": [1], field: top})
    assert ok.status == 201 and ok.json()[field] == top
    for bad in (top + 1, 10 ** 10):
        r = rig.post("/api/alarms", {"time": "06:30", "days": [1], field: bad})
        assert r.status == 422 and ("alarms[2].%s" % field) in r.message()
        r = rig.put("/api/alarms/a1", {"time": "06:30", "days": [1], field: bad})
        assert r.status == 422 and ("alarms[0].%s" % field) in r.message()
    assert len(rig.alarms()) == 2


def test_api_enforces_ramp_and_grace_bounds(rig):
    assert rig.put("/api/playback", dict(make_cfg()["playback"], grace_minutes=1440)).status == 200
    r = rig.put("/api/playback", dict(make_cfg()["playback"], grace_minutes=10 ** 13))
    assert r.status == 422 and "playback.grace_minutes" in r.message()
    assert rig.store.get()["playback"]["grace_minutes"] == 1440
    body = {"time": "06:30", "days": [1], "volume": {"start": 1, "end": 2, "ramp_seconds": 3601}}
    r = rig.post("/api/alarms", body)
    assert r.status == 422 and "volume.ramp_seconds" in r.message()


def test_put_requires_time_and_a_schedule(rig):
    before = rig.alarms()
    r = rig.put("/api/alarms/a1", {"label": "x"})
    assert r.status == 422 and r.code() == "invalid" and "time" in r.message()
    r = rig.put("/api/alarms/a1", {"label": "x", "days": [1]})
    assert r.status == 422 and "time" in r.message()
    r = rig.put("/api/alarms/a1", {"label": "x", "time": "08:00"})
    assert r.status == 422 and "days" in r.message() and "one_shot_date" in r.message()
    assert rig.alarms() == before
    ok = rig.put("/api/alarms/a1", {"label": "x", "time": "08:00", "one_shot_date": "2026-12-01", "days": []})
    assert ok.status == 200 and ok.json()["time"] == "08:00" and ok.json()["one_shot_date"] == "2026-12-01"
    ok = rig.put("/api/alarms/a1", {"time": "08:30", "days": [3]})
    assert ok.status == 200 and rig.alarms()[0]["days"] == [3] and rig.alarms()[0]["label"] == "Alarm"
    assert rig.put("/api/alarms/nope", {"label": "x"}).status == 422  # the body is checked before the id lookup


def test_controls_edge_dates_that_overflow_are_422(rig):
    for now in ("9999-12-31T23:59:59", "0001-01-01T00:00:00+05:00", "9999-12-31T23:59:59-05:00"):
        r = rig.post("/api/aod/controls", {"aod": aod_cfg(), "now": now})
        assert r.status == 422 and r.code() == "invalid" and "now" in r.message(), now


def test_controls_now_accepts_z_and_offsets_as_local_time(rig):
    cfg = aod_cfg()
    cfg["digital"].update(show_date=False)
    cfg["common"]["show_next_alarm"] = False

    def digits(now):
        r = rig.post("/api/aod/controls", {"aod": cfg, "now": now})
        assert r.status == 200, (now, r.text)
        return [c["texture"] for c in r.json()["controls"]]

    utc = datetime.strptime("2026-11-16T06:30:05", "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
    local = utc.astimezone().replace(tzinfo=None)
    expect = digits(local.strftime("%Y-%m-%dT%H:%M:%S"))
    assert digits("2026-11-16T06:30:05Z") == expect
    assert digits("2026-11-16T06:30:05z") == expect
    assert digits("2026-11-16T06:30:05+00:00") == expect
    assert digits("2026-11-16T08:30:05+02:00") == expect


def test_put_aod_survives_a_failing_port(rig):
    rig.aod.fail.update(("preview", "config_changed"))
    draft = aod_cfg("analog")
    r = rig.put("/api/aod", draft)
    assert r.status == 200 and r.json() == draft and rig.store.get()["aod"] == draft
    assert rig.aod.calls == ["preview", "config_changed"]  # the second call is tried although the first failed
    assert rig.put("/api/aod", draft).status == 200


@pytest.mark.parametrize("name", ["open", "close"])
def test_open_close_report_a_failing_port_as_502(rig, name):
    rig.aod.fail.add(name)
    r = rig.post("/api/aod/" + name)
    assert r.status == 502 and r.code() == "port_failed"
    rig.aod.fail.clear()
    assert rig.post("/api/aod/" + name).status == 200


def test_the_202_means_ringing_has_started_even_if_the_sound_fails(rig):
    rig.kodi.fail_rpc.add("Player.Open")
    rig.kodi.fail_sfx = True
    rig.kodi.fail_play.add("/s/default.wav")
    assert rig.post("/api/alarms/a1/test").status == 202
    assert rig.engine.status()["state"] == "ringing"


# ---------------------------------------------------------------- music options (Task 24b)

MUSIC_KEYS = ("aod_during_music", "music_show_now_playing", "music_show_cover_art")
MUSIC_DEFAULT = {"aod_during_music": False, "music_show_now_playing": True, "music_show_cover_art": False}


def music_body(**over):
    return dict(MUSIC_DEFAULT, **over)


def test_music_get_returns_the_defaults_for_an_untouched_settings_store(rig):
    r = rig.get("/api/music")
    assert r.status == 200 and r.json() == MUSIC_DEFAULT


def test_music_put_round_trips_through_the_settings_port(rig):
    body = {"aod_during_music": True, "music_show_now_playing": False, "music_show_cover_art": True}
    r = rig.put("/api/music", body)
    assert r.status == 200 and r.json() == body
    assert rig.get("/api/music").json() == body
    assert rig.settings.values == body                                  # the same key names as the add-on settings
    r = rig.put("/api/music", music_body())
    assert r.json() == MUSIC_DEFAULT and rig.get("/api/music").json() == MUSIC_DEFAULT


def test_music_put_only_writes_what_changed(rig):
    rig.put("/api/music", music_body())
    assert rig.settings.set_calls == []
    rig.put("/api/music", music_body(music_show_cover_art=True))
    assert rig.settings.set_calls == [("music_show_cover_art", True)]


def test_music_get_reads_what_the_kodi_dialog_stored(rig):
    rig.settings.values["aod_during_music"] = True                      # edited in Kodi's settings dialog
    assert rig.get("/api/music").json()["aod_during_music"] is True


@pytest.mark.parametrize("body,field", [
    ({"music_show_now_playing": True, "music_show_cover_art": False}, "aod_during_music"),
    ({"aod_during_music": True, "music_show_cover_art": False}, "music_show_now_playing"),
    ({"aod_during_music": True, "music_show_now_playing": True}, "music_show_cover_art"),
    ({}, "aod_during_music"),
])
def test_music_put_requires_all_three_keys(rig, body, field):
    r = rig.put("/api/music", body)
    assert r.status == 422 and field in r.message()
    assert rig.settings.set_calls == []


def test_music_put_rejects_unknown_keys(rig):
    r = rig.put("/api/music", dict(music_body(), volume=3))
    assert r.status == 422 and "volume" in r.message() and rig.settings.set_calls == []


@pytest.mark.parametrize("bad", ["true", "false", "yes", "1", 1, 0, None, [], {}, 1.0, "on"])
@pytest.mark.parametrize("key", MUSIC_KEYS)
def test_music_put_rejects_anything_but_a_real_boolean(rig, key, bad):
    r = rig.put("/api/music", music_body(**{key: bad}))
    assert r.status == 422 and key in r.message()
    assert rig.settings.set_calls == [] and rig.get("/api/music").json() == MUSIC_DEFAULT


@pytest.mark.parametrize("raw", [b"[]", b"3", b"not json", b""])
def test_music_put_needs_a_json_object(rig, raw):
    assert rig.request("PUT", "/api/music", raw=raw, headers={"Content-Type": "application/json"}).status in (400, 422)


def test_music_routes_need_auth(rig):
    assert rig.get("/api/music", auth=False).status == 401
    assert rig.put("/api/music", music_body(), auth=False).status == 401


def test_music_routes_make_no_player_calls_and_touch_no_config(rig):
    before = rig.store.get()
    rig.get("/api/music")
    rig.put("/api/music", music_body(aod_during_music=True))
    assert rig.kodi.calls == [] and rig.store.get() == before and rig.aod.calls == []


def test_a_failing_settings_write_is_a_generic_500_and_restores_the_earlier_values(tmp_path):
    class Flaky(MemorySettings):
        def set_bool(self, key, value):
            if key == "music_show_cover_art":
                raise RuntimeError("secret-internal-detail /data/addon_data")
            super().set_bool(key, value)

    flaky = Flaky()
    r = Rig(tmp_path, settings=flaky)
    try:
        resp = r.put("/api/music", music_body(aod_during_music=True, music_show_cover_art=True))
        assert resp.status == 500 and "secret" not in resp.text and "RuntimeError" not in resp.text
        assert flaky.values.get("aod_during_music", False) is False           # rolled back
    finally:
        r.server.stop()


def test_a_failing_settings_read_is_a_generic_500(tmp_path):
    settings = MemorySettings()
    settings.fail_get = True
    r = Rig(tmp_path, settings=settings)
    try:
        resp = r.get("/api/music")
        assert resp.status == 500 and "unreadable" not in resp.text
    finally:
        r.server.stop()


def test_without_a_settings_port_the_music_routes_answer_503(tmp_path):
    r = Rig(tmp_path, settings=NO_SETTINGS)
    try:
        for resp in (r.get("/api/music"), r.put("/api/music", music_body())):
            assert resp.status == 503 and resp.code() == "unavailable"
        assert r.get("/api/state").status == 200                       # everything else keeps working
    finally:
        r.server.stop()


# ---------------------------------------------------------------- fix round 1: concurrent music PUTs

def test_concurrent_music_puts_never_interleave_key_by_key(tmp_path):
    class Slow(MemorySettings):
        """Every write yields the GIL for a moment, so unlocked PUTs would interleave their keys."""

        def set_bool(self, key, value):
            time.sleep(0.01)
            super().set_bool(key, value)

    a = {"aod_during_music": True, "music_show_now_playing": False, "music_show_cover_art": True}
    b = {"aod_during_music": False, "music_show_now_playing": True, "music_show_cover_art": False}
    settings = Slow()
    r = Rig(tmp_path, settings=settings)
    try:
        statuses, snapshots = [], []

        def worker(index):
            body = a if index % 2 == 0 else b
            for _ in range(3):
                statuses.append(r.put("/api/music", body).status)
                snapshots.append(r.get("/api/music").json())

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(30)
        assert not any(t.is_alive() for t in threads)
        assert statuses == [200] * 24
        final = r.get("/api/music").json()
        assert final in (a, b)
        assert all(s in (a, b) for s in snapshots)             # a GET never sees half of a PUT either
        assert {k: settings.values.get(k) for k in a} == final
    finally:
        r.server.stop()


def test_a_rollback_never_overwrites_another_requests_successful_write(tmp_path):
    class Gate(MemorySettings):
        def __init__(self):
            super().__init__()
            self.in_first_write = threading.Event()
            self.release = threading.Event()
            self.fail_cover = True

        def set_bool(self, key, value):
            if key == "aod_during_music" and value is True and self.fail_cover and not self.in_first_write.is_set():
                self.in_first_write.set()
                self.release.wait(5)
            if key == "music_show_cover_art" and self.fail_cover and value is True:
                raise RuntimeError("write failed")
            super().set_bool(key, value)

    settings = Gate()
    r = Rig(tmp_path, settings=settings)
    try:
        failing = {"aod_during_music": True, "music_show_now_playing": True, "music_show_cover_art": True}
        other = {"aod_during_music": False, "music_show_now_playing": False, "music_show_cover_art": False}
        results = []
        t1 = threading.Thread(target=lambda: results.append(r.put("/api/music", failing).status))
        t1.start()
        assert settings.in_first_write.wait(5)
        t2 = threading.Thread(target=lambda: results.append(r.put("/api/music", other).status))
        t2.start()
        time.sleep(0.2)                                        # the second PUT waits for the first one's lock
        settings.release.set()
        t1.join(10)
        t2.join(10)
        assert sorted(results) == [200, 500]
        assert r.get("/api/music").json() == other             # the later, successful PUT stands
    finally:
        r.server.stop()


# ---------------------------------------------------------------- final security review (R2)

def test_preview_reports_a_failing_port_as_502_and_recovers(rig):
    rig.aod.fail.add("preview")
    r = rig.post("/api/aod/preview", {"aod": aod_cfg("analog")})
    assert r.status == 502 and r.code() == "port_failed"
    r = rig.post("/api/aod/preview", {"aod": None})                 # clearing the preview is a port call too
    assert r.status == 502 and r.code() == "port_failed"
    rig.aod.fail.clear()
    assert rig.post("/api/aod/preview", {"aod": aod_cfg("analog")}).status == 200
    assert rig.post("/api/aod/preview", {"aod": None}).status == 200


def test_a_preview_that_fails_validation_never_reaches_the_port(rig):
    rig.aod.fail.add("preview")
    r = rig.post("/api/aod/preview", {"aod": {"mode": "sideways"}})
    assert r.status == 422 and rig.aod.calls == []


@pytest.mark.parametrize("stored, shown", [
    ("[Errno 13] Permission denied: '/storage/.kodi/userdata/addon_data/service.alarmclock/config.json'",
     "[Errno 13] Permission denied: 'config.json'"),
    ("[Errno 2] No such file or directory: 'C:\\Users\\me\\addon_data\\config.json'",
     "[Errno 2] No such file or directory: 'config.json'"),
    ("alarms[0].time: must be HH:MM (00:00-23:59)", "alarms[0].time: must be HH:MM (00:00-23:59)"),
    ("Expecting value: line 1 column 1 (char 0)", "Expecting value: line 1 column 1 (char 0)"),
    ("aod.custom.params.size: must be 24h/12h", "aod.custom.params.size: must be 24h/12h"),
])
def test_state_config_error_never_echoes_a_directory(rig, stored, shown):
    rig.store._last_error = stored
    s = rig.get("/api/state").json()
    assert s["config_error"] == shown


def test_state_config_error_strips_a_data_directory_with_spaces(tmp_path):
    data = tmp_path / "my user" / ".kodi" / "addon data"
    data.mkdir(parents=True)
    r = Rig(data)
    try:
        shown = r.store._path
        r.store._last_error = "[Errno 13] Permission denied: '%s'" % shown
        error = r.get("/api/state").json()["config_error"]
        assert error == "[Errno 13] Permission denied: 'config.json'"
        r.store._last_error = "cannot write %s.last_good (disk full) in %s" % (shown, data)
        error = r.get("/api/state").json()["config_error"]
        assert "my user" not in error and "addon data" not in error and str(tmp_path) not in error
    finally:
        r.server.stop()


def test_without_directories_removes_known_directories_literally_even_with_odd_characters():
    from resources.lib.api import _without_directories
    known = ["/home/my user/.kodi/addon data", "C:\\Program Files\\Kodi\\addons\\service.alarmclock"]
    assert _without_directories("open /home/my user/.kodi/addon data/config.json failed", known) == "open config.json failed"
    assert _without_directories("open C:\\Program Files\\Kodi\\addons\\service.alarmclock\\x.py failed", known) == "open x.py failed"
    assert _without_directories("in /home/my user/.kodi/addon data", known) == "in "
    assert _without_directories("'/other/place/x.json'", known) == "'x.json'"          # the pattern still catches the rest
    assert _without_directories(None, known) is None
    assert _without_directories("/a/b/c.json", ["", "/", None]) == "c.json"


def test_state_config_error_of_a_corrupt_file_has_no_path(tmp_path):
    (tmp_path / "config.json").write_text("{not json")
    r = Rig(tmp_path, alarms=False)
    try:
        error = r.get("/api/state").json()["config_error"]
        assert error and str(tmp_path) not in error and "/" not in error
    finally:
        r.server.stop()


def test_state_config_error_is_null_without_a_problem(rig):
    assert rig.get("/api/state").json()["config_error"] is None


def deep(depth):
    root = {}
    cursor = root
    for _ in range(depth):
        cursor["a"] = {}
        cursor = cursor["a"]
    return root


def test_put_aod_refuses_450_levels_of_nested_params_with_a_422(rig):
    custom = aod_cfg("custom")
    custom["custom"].update(template="freeform", params=deep(450))
    before = rig.store.get()
    r = rig.put("/api/aod", custom)
    assert r.status == 422 and r.message().startswith("aod.custom.params.a: ")
    assert rig.store.get() == before
    for path in ("/api/aod/preview", "/api/aod/controls"):
        r = rig.post(path, {"aod": custom})
        assert r.status == 422 and "params" in r.message(), path
    assert rig.get("/api/state").status == 200


@pytest.mark.parametrize("params, fragment", [
    ({"k%d" % n: n for n in range(33)}, "at most 32"),
    ({"text": "x" * 201}, "at most 200 characters"),
    ({"x": [1]}, "nested values are not allowed"),
    ({"x": None}, "must be a string"),
])
def test_put_aod_refuses_oversized_or_non_flat_params(rig, params, fragment):
    custom = aod_cfg("custom")
    custom["custom"].update(template="freeform", params=params)
    r = rig.put("/api/aod", custom)
    assert r.status == 422 and fragment in r.message()


def test_put_aod_accepts_flat_scalar_params_for_the_freeform_template(rig):
    custom = aod_cfg("custom")
    custom["custom"].update(template="freeform", params={"s": "x" * 200, "n": 1, "f": 0.5, "b": False})
    assert rig.put("/api/aod", custom).status == 200


def test_json_routes_answer_415_for_other_content_types(rig):
    for method, path in (("POST", "/api/alarms"), ("PUT", "/api/aod"), ("PUT", "/api/playback"),
                         ("POST", "/api/aod/preview"), ("POST", "/api/aod/expand"), ("POST", "/api/aod/controls"),
                         ("PUT", "/api/music")):
        for content_type in ("text/plain", "application/x-www-form-urlencoded", "multipart/form-data; boundary=x"):
            r = rig.request(method, path, raw=b'{"a": 1}', headers={"Content-Type": content_type})
            assert r.status == 415 and r.code() == "unsupported_media_type", (method, path, content_type, r.status)
    assert len(rig.alarms()) == 1


def test_json_routes_accept_a_charset_parameter(rig):
    body = json.dumps(make_cfg()["playback"]).encode()
    r = rig.request("PUT", "/api/playback", raw=body, headers={"Content-Type": "application/json; charset=utf-8"})
    assert r.status == 200

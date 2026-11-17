"""REST API routes (Task 19): a real ApiServer on port 0, a real ConfigStore in a temp dir and the real engine on FakeKodi."""
from __future__ import annotations

import copy
import http.client
import json
import threading
import time

import pytest

from resources.lib import config as config_module
from resources.lib.aod import templates
from resources.lib.api import MAX_ALARMS, ApiDeps, register_routes
from resources.lib.config import ConfigStore
from resources.lib.engine import AlarmEngine
from resources.lib.playback import Playback
from resources.lib.server import ApiServer, Router
from tests.fakes import FakeKodi
from tests.helpers import T, make_alarm, make_cfg

PW = "s3cret-pw"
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

    def open(self):
        self.calls.append("open")

    def close(self):
        self.calls.append("close")

    def preview(self, aod_cfg):
        self.calls.append("preview")
        self.previews.append(aod_cfg)

    def config_changed(self):
        self.calls.append("config_changed")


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


class Rig:
    def __init__(self, tmp_path, media=VIDEO, alarms=True):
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
        self.router = Router()
        register_routes(self.router, ApiDeps(self.store, self.engine, self.aod, self.playback, clock=self.clock,
                                             now=lambda: self.now))
        self.server = ApiServer(host="127.0.0.1", port=0, password=PW, web_root=str(tmp_path), builtin_root=str(tmp_path),
                                router=self.router, poll_interval=0.01)
        self.server.start()

    def request(self, method, path, body=None, auth=True, raw=None, headers=None):
        hdrs = dict(headers or {})
        data = raw
        if body is not None:
            data = json.dumps(body).encode()
            hdrs["Content-Type"] = "application/json"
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
    assert rig.post("/api/alarm/dismiss").status == 409  # snoozed is not ringing
    rig.now = T(2026, 11, 16, 6, 10)
    rig.engine.tick()
    assert rig.engine.status()["state"] == "ringing"
    assert rig.post("/api/alarm/dismiss").json() == {"ok": True}
    assert rig.engine.status()["state"] == "idle"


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
    assert s["config"] == rig.store.get()
    assert s["next_alarm"] == {"id": "a1", "fire_at": "2026-11-16T06:30:00"}
    assert s["ringing"]["state"] == "idle" and s["config_error"] is None and s["using_last_good"] is False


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
    for (method, pattern), max_body in limits.items():
        assert max_body == (262144 if pattern.startswith("/api/aod") else 65536), (method, pattern)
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

BODIES = {
    ("POST", "/api/alarms"): {"time": "06:30", "days": [1]},
    ("PUT", "/api/alarms/{id}"): {"time": "06:31", "days": [1]},
    ("PUT", "/api/aod"): aod_cfg(),
    ("POST", "/api/aod/preview"): {"aod": aod_cfg()},
    ("POST", "/api/aod/expand"): {"template": "clock", "params": {}},
    ("POST", "/api/aod/controls"): {"aod": aod_cfg()},
    ("PUT", "/api/playback"): make_cfg()["playback"],
}
PLAYER_ROUTES = ("/test",)  # the only routes allowed to take over the player (a test alarm)


def exercise_all_routes(rig):
    routes = sorted(rig.router.routes, key=lambda r: r[0] == "DELETE")  # deletes last, so the others find alarm a1
    assert routes
    statuses = {}
    for method, pattern, _, _ in routes:
        if any(pattern.endswith(suffix) for suffix in PLAYER_ROUTES):
            continue
        body = BODIES.get((method, pattern))
        if body is None and method in ("POST", "PUT", "PATCH"):
            body = {}
        r = rig.request(method, pattern.replace("{id}", "a1"), body=body)
        assert r.status < 500, (method, pattern, r.status, r.text)
        statuses[(method, pattern)] = r.status
    return statuses


def test_every_non_test_route_makes_zero_player_calls(rig):
    assert set(BODIES) <= {(m, p) for m, p, _, _ in rig.router.routes}  # a typo in the table would hide a route
    statuses = exercise_all_routes(rig)
    assert statuses[("POST", "/api/aod/open")] == 200 and statuses[("PUT", "/api/alarms/{id}")] == 200
    assert statuses[("DELETE", "/api/alarms/{id}")] == 204
    assert rig.kodi.mutating_calls == []
    assert [c for c in rig.kodi.calls if c[0] not in ("Player.GetActivePlayers",)] == []


def test_zero_player_calls_with_media_playing(rig):
    rig.kodi.start_playing(VIDEO)
    rig.get("/api/state")
    exercise_all_routes(rig)
    assert rig.kodi.mutating_calls == []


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

from __future__ import annotations

import http.client
import io
import json
import os
import socket
import threading
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

import pytest

from resources.lib import server as server_module
from resources.lib.server import ApiServer, HttpError, Request, Response, Router, is_lan_ip

HERE = os.path.dirname(os.path.abspath(__file__))
MEDIA_ROOT = os.path.join(os.path.dirname(HERE), "resources", "media")
PW = "pw"
FILE_SIZE = 1000
FILE_BYTES = bytes(i % 251 for i in range(FILE_SIZE))


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class Resp:
    def __init__(self, status: int, headers, body: bytes) -> None:
        self.status = status
        self.headers = headers
        self.body = body

    def header(self, name: str) -> Optional[str]:
        return self.headers.get(name)

    def json(self):
        return json.loads(self.body.decode("utf-8"))

    def error_code(self) -> str:
        return self.json()["error"]["code"]


class Client:
    def __init__(self, port: int) -> None:
        self.port = port

    def request(self, method, path, body=None, headers=None, json_body=None, auth=None, cookie=None) -> Resp:
        hdrs = dict(headers or {})
        if json_body is not None:
            body = json.dumps(json_body).encode()
        if body is not None:  # JSON routes need it (415 otherwise); the routes that ignore the type do not mind
            hdrs.setdefault("Content-Type", "application/json")
        if auth is not None:
            hdrs["Authorization"] = auth
        if cookie is not None:
            hdrs["Cookie"] = cookie
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.request(method, path, body=body, headers=hdrs)
            r = conn.getresponse()
            return Resp(r.status, r.msg, r.read())
        finally:
            conn.close()

    def get(self, path, **kw) -> Resp:
        return self.request("GET", path, **kw)

    def post_json(self, path, data, **kw) -> Resp:
        return self.request("POST", path, json_body=data, **kw)

    def login(self, password: str = PW) -> str:
        r = self.post_json("/api/login", {"password": password})
        assert r.status == 200, r.body
        return r.header("Set-Cookie").split(";")[0]


def raw_exchange(port: int, data: bytes, read_timeout: float = 3.0) -> bytes:
    """Send raw bytes, read until the server closes the connection (or the timeout passes)."""
    s = socket.create_connection(("127.0.0.1", port), timeout=read_timeout)
    try:
        s.sendall(data)
        out = b""
        while True:
            try:
                chunk = s.recv(65536)
            except socket.timeout:
                break
            if not chunk:
                break
            out += chunk
        return out
    finally:
        s.close()


def status_of(raw: bytes) -> int:
    return int(raw.split(b" ", 2)[1])


@dataclass
class Env:
    server: ApiServer
    client: Client
    clock: Clock
    web_root: str
    outside: str
    test_file: str

    @property
    def port(self) -> int:
        return self.server.port


def build_router(test_file: str) -> Router:
    r = Router()
    r.add("GET", "/api/items/{id}", lambda req: Response(body={"id": req.params["id"]}))
    r.add("DELETE", "/api/items/{id}", lambda req: Response(body={"deleted": req.params["id"]}))
    r.add("GET", "/api/items/special", lambda req: Response(body={"id": "LITERAL"}))
    r.add("POST", "/api/echo", lambda req: Response(body={"got": req.json()}))
    for m in ("POST", "PUT", "PATCH", "DELETE"):
        r.add(m, "/api/mutate", lambda req: Response(body={"ok": True}))
    r.add("POST", "/api/small", lambda req: Response(body={"n": len(req.body())}), max_body=10)
    r.add("POST", "/api/ignore", lambda req: Response(body={"ok": True}), max_body=1024)

    def upload(req: Request) -> Response:
        total = 0
        while True:
            chunk = req.stream.read(65536)
            if not chunk:
                break
            total += len(chunk)
        return Response(body={"n": total})

    r.add("PUT", "/api/upload", upload, max_body=4 * 1024 * 1024)
    r.add("GET", "/api/test-file", lambda req: Response(file_path=test_file, content_type="audio/mpeg"))
    r.add("GET", "/api/missing-file", lambda req: Response(file_path=test_file + ".nope", content_type="audio/mpeg"))

    def boom(req: Request) -> Response:
        raise RuntimeError("secret internal detail /home/user/x.py")

    r.add("GET", "/api/boom", boom)

    def teapot(req: Request) -> Response:
        raise HttpError(418, "teapot", "short and stout")

    r.add("GET", "/api/teapot", teapot)
    r.add("GET", "/api/html", lambda req: Response(body=b"<p>x</p>", content_type="text/html; charset=utf-8"))
    r.add("GET", "/api/open", lambda req: Response(body={"open": True}), auth=False)
    r.add("GET", "/api/info", lambda req: Response(body={"ua": req.headers.get("USER-AGENT"), "ip": req.client_ip, "q": req.query, "path": req.path}))
    r.add("GET", "/api/bad-json", lambda req: Response(body={"x": {1, 2}}))
    r.add("GET", "/api/nan", lambda req: Response(body={"x": float("nan")}))
    r.add("GET", "/api/str-body", lambda req: Response(body="h\u00e9llo"))
    r.add("GET", "/api/str-html", lambda req: Response(body="<b>x</b>", content_type="text/html; charset=utf-8"))
    r.add("GET", "/api/bad-type", lambda req: Response(body=12345))
    r.add("GET", "/api/bad-status", lambda req: Response(status="200", body={"a": 1}))
    r.add("GET", "/api/nocontent", lambda req: Response(status=204))
    r.add("GET", "/api/headers", lambda req: Response(body={"x": 1}, headers={"X-Custom": "yes\r\nInjected: 1"}))
    return r


@pytest.fixture
def make_env(tmp_path):
    started: List[ApiServer] = []
    before = set(threading.enumerate())

    def factory(password: str = PW, **kw) -> Env:
        web = tmp_path / "web"
        outside = tmp_path / "outside"
        if not web.exists():
            (web / "js").mkdir(parents=True)
            (web / "css").mkdir()
            outside.mkdir()
            (web / "index.html").write_text("<!doctype html><title>t</title><script src='/js/app.js'></script>")
            (web / "js" / "app.js").write_text("console.log('hi');")
            (web / "css" / "app.css").write_text("body{}")
            (web / "data.json").write_text("{}")
            (web / "logo.svg").write_text("<svg xmlns='http://www.w3.org/2000/svg'/>")
            (web / "font.woff2").write_bytes(b"wOF2")
            (web / "pic.png").write_bytes(b"\x89PNG\r\n")
            (web / "blob.xyz").write_bytes(b"abc")
            (web / ".hidden").write_text("nope")
            (web / "sub").mkdir()
            (web / "sub" / "index.html").write_text("<p>sub</p>")
            (outside / "secret.txt").write_text("TOP SECRET")
            os.symlink(str(outside), str(web / "escape"))
            os.symlink(str(outside / "secret.txt"), str(web / "link.txt"))
            os.symlink(str(web / "js" / "app.js"), str(web / "inner-link.js"))
            (tmp_path / "builtin" / "digits").mkdir(parents=True)
            (tmp_path / "builtin" / "notes.txt").write_text("not served")
            (tmp_path / "builtin" / "pic.PNG").write_bytes(b"\x89PNG\r\n")
            (tmp_path / "builtin" / "digits" / "0.png").write_bytes(b"\x89PNG\r\n")
        test_file = tmp_path / "test.bin"
        if not test_file.exists():
            test_file.write_bytes(FILE_BYTES)
        clock = kw.pop("clock", None) or Clock()
        kw.setdefault("builtin_root", MEDIA_ROOT)
        kw.setdefault("poll_interval", 0.01)
        srv = ApiServer(host="127.0.0.1", port=0, password=password, web_root=str(web), router=build_router(str(test_file)), clock=clock, **kw)
        srv.start()
        started.append(srv)
        return Env(srv, Client(srv.port), clock, str(web), str(outside), str(test_file))

    yield factory
    for s in started:
        s.stop()
    deadline = time.time() + 3
    while time.time() < deadline:
        leaked = [t for t in threading.enumerate() if t not in before and t.is_alive()]
        if not leaked:
            break
        time.sleep(0.02)
    assert not leaked, "leaked threads: %r" % leaked


@pytest.fixture
def env(make_env) -> Env:
    return make_env()


# ---------------------------------------------------------------- construction / lifecycle

def test_empty_password_refused(tmp_path):
    with pytest.raises(ValueError):
        ApiServer(host="127.0.0.1", port=0, password="", web_root=str(tmp_path), builtin_root=str(tmp_path), router=Router())


def test_start_binds_immediately_and_stop_is_idempotent(tmp_path):
    srv = ApiServer(host="127.0.0.1", port=0, password=PW, web_root=str(tmp_path), builtin_root=str(tmp_path), router=Router())
    srv.stop()  # safe without start
    srv.start()
    assert srv.port > 0
    assert Client(srv.port).get("/api/ping", auth="Bearer " + PW).status == 200
    srv.stop()
    srv.stop()
    with pytest.raises(OSError):
        socket.create_connection(("127.0.0.1", srv.port), timeout=1)


def test_port_in_use_raises_oserror(tmp_path):
    blocker = socket.socket()
    blocker.bind(("127.0.0.1", 0))
    blocker.listen(1)
    try:
        srv = ApiServer(host="127.0.0.1", port=blocker.getsockname()[1], password=PW, web_root=str(tmp_path), builtin_root=str(tmp_path), router=Router())
        with pytest.raises(OSError):
            srv.start()
        srv.stop()
    finally:
        blocker.close()


def test_restart_drops_sessions(make_env):
    e = make_env()
    cookie = e.client.login()
    assert e.client.get("/api/ping", cookie=cookie).status == 200
    e.server.stop()
    e.server.start()
    assert Client(e.server.port).get("/api/ping", cookie=cookie).status == 401


def test_builtin_routes_cannot_be_overridden(tmp_path):
    for method, path in (("GET", "/api/ping"), ("POST", "/api/login"), ("POST", "/api/logout")):
        r = Router()
        r.add(method, path, lambda req: Response())
        with pytest.raises(ValueError):
            ApiServer(host="127.0.0.1", port=0, password=PW, web_root=str(tmp_path), builtin_root=str(tmp_path), router=r)


def test_caller_router_is_not_mutated(tmp_path):
    r = Router()
    r.add("GET", "/api/x", lambda req: Response())
    ApiServer(host="127.0.0.1", port=0, password=PW, web_root=str(tmp_path), builtin_root=str(tmp_path), router=r)
    assert [x[:2] for x in r.routes] == [("GET", "/api/x")]


# ---------------------------------------------------------------- router unit tests

def test_router_duplicates_and_validation():
    r = Router()
    r.add("GET", "/api/a/{id}", lambda req: Response())
    with pytest.raises(ValueError):
        r.add("get", "/api/a/{id}", lambda req: Response())
    with pytest.raises(ValueError):
        r.add("GET", "/api/a/{other}", lambda req: Response())  # same shape, ambiguous
    r.add("POST", "/api/a/{id}", lambda req: Response())
    for bad in ("api/a", "/api/{a", "/api/{a}{b}", "/api/{a}/{a}", "/api/x{a}", "/api//x", ""):
        with pytest.raises(ValueError):
            r.add("GET", bad, lambda req: Response())
    with pytest.raises(ValueError):
        r.add("TRACE", "/api/t", lambda req: Response())


def test_router_routes_and_requiring_auth():
    r = Router()
    r.add("GET", "/api/a", lambda req: Response(), max_body=7)
    r.add("POST", "/api/open", lambda req: Response(), auth=False)
    assert r.routes == [("GET", "/api/a", True, 7), ("POST", "/api/open", False, 65536)]
    assert r.routes_requiring_auth() == [("GET", "/api/a")]


def test_router_resolve_params_literal_priority_and_405():
    r = Router()
    r.add("GET", "/api/items/{id}", lambda req: Response())
    r.add("GET", "/api/items/special", lambda req: Response())
    r.add("PUT", "/api/items/{id}", lambda req: Response())
    m = r.resolve("GET", "/api/items/special")
    assert m.route.pattern == "/api/items/special"
    m = r.resolve("GET", "/api/items/a%20b")
    assert m.route.pattern == "/api/items/{id}" and m.params == {"id": "a b"}
    m = r.resolve("DELETE", "/api/items/x")
    assert m.route is None and m.allowed == ["GET", "HEAD", "PUT"]
    m = r.resolve("GET", "/api/nothing")
    assert m.route is None and m.allowed == []


@pytest.mark.parametrize("raw", [
    "/api/items/", "/api/items", "/api/items/a/b", "/api//items/a",
    "/api/items/..", "/api/items/%2e%2e", "/api/items/%2E%2E", "/api/items/.", "/api/items/a%2fb", "/api/items/a%2Fb",
    "/api/items/..%2f..%2fetc", "/api/items/a%00b", "/api/items/%ff",
])
def test_router_rejects_unsafe_or_unmatched(raw):
    r = Router()
    r.add("GET", "/api/items/{id}", lambda req: Response())
    m = r.resolve("GET", raw)
    assert m.route is None and m.allowed == []


def test_router_decodes_exactly_once():
    r = Router()
    r.add("GET", "/api/items/{id}", lambda req: Response())
    assert r.resolve("GET", "/api/items/a%252fb").params == {"id": "a%2fb"}
    assert r.resolve("GET", "/api/items/caf%C3%A9").params == {"id": "caf\u00e9"}


# ---------------------------------------------------------------- is_lan_ip

@pytest.mark.parametrize("ip", [
    "127.0.0.1", "127.8.9.10", "192.168.1.5", "10.0.0.1", "10.255.255.255", "172.16.0.1", "172.31.255.255", "169.254.10.1",
    "::1", "fe80::1", "fe80::1%eth0", "fd00::1", "fc00::1",
    "::ffff:127.0.0.1", "::ffff:192.168.1.5", "::ffff:10.1.2.3", "::ffff:172.20.0.1",
])
def test_is_lan_ip_accepts(ip):
    assert is_lan_ip(ip)


@pytest.mark.parametrize("ip", [
    "8.8.8.8", "1.1.1.1", "172.15.255.255", "172.32.0.1", "100.64.0.1", "0.0.0.0", "255.255.255.255", "192.169.0.1", "11.0.0.1",
    "2001:4860:4860::8888", "fe00::1", "fec0::1", "::", "ff02::1", "::ffff:8.8.8.8",
    "", " 127.0.0.1", "not-an-ip", "999.1.1.1", "127.0.0.1\n", "1.2.3", "::1::2", None, 12345, b"127.0.0.1",
])
def test_is_lan_ip_rejects_and_never_raises(ip):
    assert not is_lan_ip(ip)


def test_lan_only():
    assert all(is_lan_ip(i) for i in ["127.0.0.1", "192.168.1.5", "10.0.0.1", "172.16.0.1", "::1", "fe80::1", "fd00::1"])
    assert not is_lan_ip("8.8.8.8") and not is_lan_ip("2001:4860:4860::8888")


def test_non_lan_client_gets_403_before_anything_else(make_env, monkeypatch):
    monkeypatch.setattr(ApiServer, "resolve_client_ip", lambda self, addr: "8.8.8.8")
    e = make_env()
    for path in ("/api/ping", "/", "/builtin/black.png", "/api/nothing"):
        r = e.client.get(path, auth="Bearer " + PW)
        assert r.status == 403 and r.error_code() == "forbidden"
    r = e.client.post_json("/api/login", {"password": PW})
    assert r.status == 403 and r.header("Set-Cookie") is None
    # a body is never read: oversized Content-Length gets 403, not 413
    raw = raw_exchange(e.port, b"POST /api/echo HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: 99999999\r\n\r\n")
    assert status_of(raw) == 403 and b"Connection: close" in raw


def test_client_ip_ignores_forwarded_headers(env):
    r = env.client.get("/api/info", auth="Bearer " + PW, headers={"X-Forwarded-For": "8.8.8.8", "X-Real-IP": "8.8.8.8", "Forwarded": "for=8.8.8.8"})
    assert r.status == 200 and r.json()["ip"] == "127.0.0.1"


# ---------------------------------------------------------------- auth

def test_every_registered_route_requires_auth(env):
    routes = env.server.router.routes_requiring_auth()
    assert ("GET", "/api/ping") in routes and ("POST", "/api/logout") in routes and len(routes) > 8
    for method, pattern in routes:
        path = pattern.replace("{id}", "abc")
        body = b"{}" if method in ("POST", "PUT", "PATCH") else None
        assert env.client.request(method, path, body=body).status == 401, (method, pattern)
    assert ("POST", "/api/login") not in routes


def test_unauthenticated_route_is_public(env):
    assert env.client.get("/api/open").status == 200


def test_bearer_and_cookie_auth(env):
    assert env.client.get("/api/ping", auth="Bearer pw").status == 200
    assert env.client.get("/api/ping", auth="bearer pw").status == 200
    r = env.client.post_json("/api/login", {"password": "pw"})
    assert r.status == 200 and r.json() == {"ok": True}
    cookie = r.header("Set-Cookie")
    assert "HttpOnly" in cookie and "SameSite=Strict" in cookie and "Path=/" in cookie and "Max-Age=43200" in cookie
    assert cookie.startswith("alarmclock_session=") and len(cookie.split(";")[0]) > len("alarmclock_session=") + 30
    assert env.client.get("/api/ping", cookie=cookie).status == 200
    assert env.client.get("/api/ping", cookie="a=b; " + cookie.split(";")[0] + "; c=d").status == 200


def test_bad_credentials_rejected(env):
    assert env.client.get("/api/ping", auth="Bearer nope").status == 401
    assert env.client.get("/api/ping", auth="Bearer").status == 401
    assert env.client.get("/api/ping", auth="Basic cHc6").status == 401
    assert env.client.get("/api/ping", auth="pw").status == 401
    assert env.client.get("/api/ping", cookie="alarmclock_session=forged").status == 401
    assert env.client.get("/api/ping", cookie="alarmclock_session=").status == 401
    assert env.client.get("/api/ping", cookie="\x01;;==session").status == 401
    r = env.client.get("/api/ping")
    assert r.status == 401 and r.error_code() == "unauthorized"


def test_non_ascii_password(make_env):
    e = make_env(password="p\u00e4ssw\u00f6rd")
    assert e.client.post_json("/api/login", {"password": "p\u00e4ssw\u00f6rd"}).status == 200
    assert e.client.request("GET", "/api/ping", headers={"Authorization": b"Bearer p\xc3\xa4ssw\xc3\xb6rd".decode("latin-1")}).status == 200


def test_login_validation(env):
    assert env.client.post_json("/api/login", {"password": "bad"}).status == 401
    assert env.client.post_json("/api/login", {}).status == 401
    assert env.client.post_json("/api/login", {"password": 5}).status == 401
    assert env.client.post_json("/api/login", ["pw"]).status == 401
    assert env.client.post_json("/api/login", {"password": "\ud800"}).status == 401
    env.clock.advance(61)  # the five failures above used up the rate limit
    r = env.client.request("POST", "/api/login", body=b"not json")
    assert r.status == 400 and r.error_code() == "bad_json"
    r = env.client.request("POST", "/api/login", body=b"x" * 5000)
    assert r.status == 413 and r.error_code() == "payload_too_large"


def test_logout_clears_session_and_cookie(env):
    cookie = env.client.login()
    r = env.client.request("POST", "/api/logout", body=b"", cookie=cookie)
    assert r.status == 200 and r.json() == {"ok": True}
    sc = r.header("Set-Cookie")
    assert sc.startswith("alarmclock_session=;") and "Max-Age=0" in sc and "HttpOnly" in sc
    assert env.client.get("/api/ping", cookie=cookie).status == 401
    assert env.client.request("POST", "/api/logout", body=b"").status == 401


def test_wrong_password_401_then_rate_limited(env):
    codes = [env.client.post_json("/api/login", {"password": "bad"}).status for _ in range(6)]
    assert codes[:5] == [401] * 5 and codes[5] == 429
    r = env.client.post_json("/api/login", {"password": "bad"})
    assert r.status == 429 and r.error_code() == "rate_limited" and int(r.header("Retry-After")) >= 1
    # even the right password is refused while limited
    assert env.client.post_json("/api/login", {"password": PW}).status == 429


def test_rate_limit_window_expires(env):
    for _ in range(5):
        assert env.client.post_json("/api/login", {"password": "bad"}).status == 401
    r = env.client.post_json("/api/login", {"password": "bad"})
    assert r.status == 429 and 1 <= int(r.header("Retry-After")) <= 60
    env.clock.advance(59)
    assert env.client.post_json("/api/login", {"password": PW}).status == 429
    env.clock.advance(2)
    assert env.client.post_json("/api/login", {"password": PW}).status == 200


def test_successful_login_resets_counter(env):
    for _ in range(4):
        assert env.client.post_json("/api/login", {"password": "bad"}).status == 401
    assert env.client.post_json("/api/login", {"password": PW}).status == 200
    for _ in range(4):
        assert env.client.post_json("/api/login", {"password": "bad"}).status == 401


def test_failed_bearer_attempts_share_the_rate_limit(env):
    codes = [env.client.get("/api/ping", auth="Bearer wrong%d" % i).status for i in range(6)]
    assert codes[:5] == [401] * 5 and codes[5] == 429
    r = env.client.get("/api/ping", auth="Bearer " + PW)  # a correct guess is not an oracle while limited
    assert r.status == 429 and int(r.header("Retry-After")) >= 1
    assert env.client.post_json("/api/login", {"password": PW}).status == 429
    env.clock.advance(61)
    assert env.client.get("/api/ping", auth="Bearer " + PW).status == 200


def test_bearer_success_does_not_reset_login_counter(env):
    for _ in range(4):
        assert env.client.post_json("/api/login", {"password": "bad"}).status == 401
    assert env.client.get("/api/ping", auth="Bearer " + PW).status == 200
    assert env.client.post_json("/api/login", {"password": "bad"}).status == 401
    assert env.client.post_json("/api/login", {"password": "bad"}).status == 429


def test_valid_cookie_still_works_while_ip_is_limited(env):
    cookie = env.client.login()
    for _ in range(5):
        env.client.post_json("/api/login", {"password": "bad"})
    assert env.client.post_json("/api/login", {"password": "bad"}).status == 429
    assert env.client.get("/api/ping", cookie=cookie).status == 200


def test_session_cap_evicts_oldest(env):
    cookies = [env.client.login() for _ in range(33)]
    assert env.client.get("/api/ping", cookie=cookies[0]).status == 401
    assert all(env.client.get("/api/ping", cookie=c).status == 200 for c in cookies[1:])
    assert len(env.server.sessions) == 32


def test_session_expires_after_12_hours(env):
    cookie = env.client.login()
    env.clock.advance(12 * 3600 - 1)
    assert env.client.get("/api/ping", cookie=cookie).status == 200
    env.clock.advance(2)
    assert env.client.get("/api/ping", cookie=cookie).status == 401


def test_session_store_unit():
    from resources.lib.httpcore import SessionStore
    clock = Clock()
    s = SessionStore(clock, ttl=100, cap=3)
    t1 = s.create()
    assert len(t1) >= 40 and s.valid(t1) and not s.valid("") and not s.valid(None)
    clock.advance(60)
    t2 = s.create()
    t3 = s.create()
    assert len({t1, t2, t3}) == 3
    clock.advance(50)  # t1 expired
    assert not s.valid(t1) and s.valid(t2)
    s.create()
    s.create()
    assert len(s) == 3 and not s.valid(t2)
    s.revoke(t3)
    s.revoke("unknown")
    s.clear()
    assert len(s) == 0


def test_rate_limiter_unit_is_bounded():
    from resources.lib.httpcore import RateLimiter
    clock = Clock()
    rl = RateLimiter(clock, limit=3, window=10, max_entries=50)
    for i in range(500):
        rl.record_failure("10.0.%d.%d" % (i // 250, i % 250))
        assert len(rl) <= 50
    for _ in range(3):
        rl.record_failure("1.1.1.1")
    assert rl.retry_after("1.1.1.1") == 10
    clock.advance(4.2)
    assert rl.retry_after("1.1.1.1") == 6
    clock.advance(6)
    assert rl.retry_after("1.1.1.1") == 0
    rl.record_failure("2.2.2.2")
    rl.reset("2.2.2.2")
    rl.reset("never-seen")
    assert rl.retry_after("2.2.2.2") == 0


# ---------------------------------------------------------------- CSRF / CORS

def test_no_cors_headers(env):
    r = env.client.get("/api/ping", auth="Bearer pw", headers={"Origin": "http://evil.example"})
    assert r.header("Access-Control-Allow-Origin") is None
    r = env.client.request("OPTIONS", "/api/echo", headers={"Origin": "http://evil.example", "Access-Control-Request-Method": "POST"})
    assert r.status == 405 and r.header("Access-Control-Allow-Origin") is None and r.header("Access-Control-Allow-Methods") is None
    r = env.client.request("OPTIONS", "/api/nothing")
    assert r.status == 404 and r.header("Access-Control-Allow-Origin") is None


def test_origin_must_match_host_for_state_changing_cookie_requests(env):
    host = "127.0.0.1:%d" % env.port
    r = env.client.post_json("/api/login", {"password": PW}, headers={"Origin": "http://evil.example"})
    assert r.status == 403 and r.error_code() == "bad_origin" and r.header("Set-Cookie") is None
    r = env.client.post_json("/api/login", {"password": PW}, headers={"Origin": "null"})
    assert r.status == 403 and r.error_code() == "bad_origin"
    r = env.client.post_json("/api/login", {"password": PW}, headers={"Origin": "http://" + host})
    assert r.status == 200
    cookie = r.header("Set-Cookie").split(";")[0]
    for method in ("POST", "PUT", "PATCH", "DELETE"):
        r = env.client.request(method, "/api/mutate", body=b"{}", cookie=cookie, headers={"Origin": "http://evil.example:%d" % env.port})
        assert r.status == 403 and r.error_code() == "bad_origin", method
    r = env.client.request("POST", "/api/echo", body=b"{}", cookie=cookie, headers={"Origin": "http://" + host})
    assert r.status == 200
    r = env.client.request("POST", "/api/echo", body=b"{}", cookie=cookie)  # no Origin header (curl, same-origin GET-like)
    assert r.status == 200
    # safe methods are not checked, bearer requests are exempt
    assert env.client.get("/api/ping", cookie=cookie, headers={"Origin": "http://evil.example"}).status == 200
    r = env.client.request("POST", "/api/echo", body=b"{}", auth="Bearer " + PW, headers={"Origin": "http://evil.example"})
    assert r.status == 200


# ---------------------------------------------------------------- body limits

def test_body_over_limit_413_without_reading(env):
    raw = raw_exchange(env.port, b"POST /api/echo HTTP/1.1\r\nHost: 127.0.0.1\r\nAuthorization: Bearer pw\r\nContent-Length: 10000000\r\n\r\n")
    assert status_of(raw) == 413 and b"Connection: close" in raw and b"payload_too_large" in raw
    # route specific limit; exactly at the limit passes
    assert env.client.request("POST", "/api/small", body=b"x" * 10, auth="Bearer pw").json() == {"n": 10}
    r = env.client.request("POST", "/api/small", body=b"x" * 11, auth="Bearer pw")
    assert r.status == 413 and r.error_code() == "payload_too_large"
    # a big upload route accepts bodies the default route refuses
    big = b"y" * (1024 * 1024)
    assert env.client.request("PUT", "/api/upload", body=big, auth="Bearer pw").json() == {"n": len(big)}


def test_expect_continue_not_granted_for_oversized_body(env):
    raw = raw_exchange(env.port, b"POST /api/echo HTTP/1.1\r\nHost: 127.0.0.1\r\nAuthorization: Bearer pw\r\nExpect: 100-continue\r\nContent-Length: 10000000\r\n\r\n")
    assert status_of(raw) == 413 and b"100 Continue" not in raw
    s = socket.create_connection(("127.0.0.1", env.port), timeout=3)
    try:
        s.sendall(b"POST /api/echo HTTP/1.1\r\nHost: 127.0.0.1\r\nAuthorization: Bearer pw\r\nContent-Type: application/json\r\n"
                  b"Expect: 100-continue\r\nContent-Length: 2\r\n\r\n")
        assert s.recv(100) == b"HTTP/1.1 100 Continue\r\n\r\n"
        s.sendall(b"{}")
        data = b""
        while b'"got"' not in data:
            data += s.recv(4096)
        assert status_of(data) == 200
    finally:
        s.close()


def test_missing_content_length_is_411(env):
    for method, path in (("POST", "/api/echo"), ("PUT", "/api/upload"), ("PATCH", "/api/mutate")):
        raw = raw_exchange(env.port, ("%s %s HTTP/1.1\r\nHost: 127.0.0.1\r\nAuthorization: Bearer pw\r\n\r\n" % (method, path)).encode(), read_timeout=1)
        assert status_of(raw) == 411 and b"length_required" in raw and b"Connection: close" in raw, method
    # GET and DELETE without a body need no Content-Length
    assert env.client.get("/api/ping", auth="Bearer pw").status == 200
    assert env.client.request("DELETE", "/api/items/1", auth="Bearer pw").status == 200


@pytest.mark.parametrize("value", ["abc", "-1", "1 2", "1.5", "+5", "\u00b2", "", "99999999999999999999999", "0x10"])
def test_bad_content_length_is_400(env, value):
    raw = raw_exchange(env.port, ("POST /api/echo HTTP/1.1\r\nHost: 127.0.0.1\r\nAuthorization: Bearer pw\r\nContent-Length: %s\r\n\r\n" % value).encode("latin-1"), read_timeout=1)
    assert status_of(raw) == 400 and b"bad_request" in raw, raw


def test_conflicting_content_lengths_are_400(env):
    raw = raw_exchange(env.port, b"POST /api/echo HTTP/1.1\r\nHost: 127.0.0.1\r\nAuthorization: Bearer pw\r\nContent-Length: 2\r\nContent-Length: 3\r\n\r\n{}", read_timeout=1)
    assert status_of(raw) == 400


def test_chunked_request_bodies_are_refused_with_411(env):
    req = (b"POST /api/echo HTTP/1.1\r\nHost: 127.0.0.1\r\nAuthorization: Bearer pw\r\nTransfer-Encoding: chunked\r\n\r\n"
           b"2\r\n{}\r\n0\r\n\r\n")
    raw = raw_exchange(env.port, req)
    assert status_of(raw) == 411 and b"Connection: close" in raw and b"length_required" in raw
    both = req.replace(b"Transfer-Encoding: chunked\r\n", b"Transfer-Encoding: chunked\r\nContent-Length: 2\r\n")
    assert status_of(raw_exchange(env.port, both)) == 411


def test_unread_body_closes_connection(env):
    # 401 answers before the body is read; the leftover bytes must not be parsed as the next request
    s = socket.create_connection(("127.0.0.1", env.port), timeout=3)
    try:
        s.sendall(b"POST /api/ignore HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: 40\r\n\r\n" + b"GET /api/open HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
        data = b""
        while True:
            chunk = s.recv(4096)
            if not chunk:
                break
            data += chunk
        assert data.count(b"HTTP/1.1 ") == 1 and status_of(data) == 401 and b"Connection: close" in data
    finally:
        s.close()


def test_body_consumed_by_handler_keeps_connection_alive(env):
    conn = http.client.HTTPConnection("127.0.0.1", env.port, timeout=5)
    try:
        for _ in range(3):
            conn.request("POST", "/api/echo", body=b'{"a": 1}', headers={"Authorization": "Bearer pw", "Content-Type": "application/json"})
            r = conn.getresponse()
            assert r.status == 200 and json.loads(r.read()) == {"got": {"a": 1}}
    finally:
        conn.close()


def test_truncated_body_does_not_wedge(env):
    s = socket.create_connection(("127.0.0.1", env.port), timeout=3)
    s.sendall(b"POST /api/echo HTTP/1.1\r\nHost: 127.0.0.1\r\nAuthorization: Bearer pw\r\nContent-Length: 50\r\n\r\n{")
    s.close()
    assert env.client.get("/api/ping", auth="Bearer pw").status == 200


# ---------------------------------------------------------------- JSON bodies, errors

def test_malformed_json_400_and_unknown_route_404_and_wrong_method_405(env):
    r = env.client.request("POST", "/api/echo", body=b"{nope", auth="Bearer pw")
    assert r.status == 400 and r.error_code() == "bad_json"
    r = env.client.get("/api/nothing", auth="Bearer pw")
    assert r.status == 404 and r.error_code() == "not_found"
    r = env.client.request("PUT", "/api/echo", body=b"{}", auth="Bearer pw")
    assert r.status == 405 and r.error_code() == "method_not_allowed" and r.header("Allow") == "POST"
    r = env.client.request("POST", "/api/items/3", body=b"{}", auth="Bearer pw")
    assert r.status == 405 and r.header("Allow") == "DELETE, GET, HEAD"
    r = env.client.get("/api/items/3", auth="Bearer pw")
    assert r.json() == {"id": "3"}


@pytest.mark.parametrize("body", [b"", b"\xff\xfe{}", b"42", b'"str"', b"null", b"true", b"[1,", b"{'a': 1}", b"NaN", b"[" * 30000 + b"]" * 30000, b"\xef\xbb\xbf{}"])
def test_request_json_rejects_non_object_or_array(env, body):
    r = env.client.request("POST", "/api/echo", body=body, auth="Bearer pw", headers={"Content-Length": str(len(body))} if body else None)
    assert r.status == 400 and r.error_code() == "bad_json", body[:20]


def test_request_json_accepts_object_and_array(env):
    assert env.client.post_json("/api/echo", {"a": [1, 2]}, auth="Bearer pw").json() == {"got": {"a": [1, 2]}}
    assert env.client.post_json("/api/echo", [1, "\u00e4"], auth="Bearer pw").json() == {"got": [1, "\u00e4"]}


def test_deeply_nested_json_is_400_not_500(env):
    body = b"[" * 20000 + b"]" * 20000
    r = env.client.request("POST", "/api/echo", body=body, auth="Bearer pw")
    assert r.status == 400 and r.error_code() == "bad_json"
    assert env.client.get("/api/ping", auth="Bearer pw").status == 200


def test_request_json_unit():
    def make(body: bytes, limit: int = 100, declared: Optional[int] = None) -> Request:
        return Request("POST", "/x", {}, {"Content-Type": "application/json; charset=utf-8"}, len(body) if declared is None else declared, io.BytesIO(body), {}, "127.0.0.1", limit)

    assert make(b'{"a": 1}').json() == {"a": 1}
    assert make(b"[1]").json() == [1]
    for bad in (b"", b"1", b"\xff", b"{", b'"x"'):
        with pytest.raises(HttpError) as ei:
            make(bad).json()
        assert (ei.value.status, ei.value.code) == (400, "bad_json")
    with pytest.raises(HttpError) as ei:
        make(b'{"a": 1}', declared=50).json()  # fewer bytes than declared
    assert ei.value.status == 400
    with pytest.raises(HttpError) as ei:
        make(b"{}" + b" " * 200, limit=100).json()
    assert ei.value.status == 413
    r = make(b"{}")
    assert r.headers.get("content-type") == "application/json; charset=utf-8" and r.headers.get("CONTENT-TYPE") == "application/json; charset=utf-8" and "cOnTeNt-TyPe" in r.headers
    assert r.json() == {} and r.json() == {}  # cached


def test_query_is_flat_first_value_wins(env):
    r = env.client.get("/api/info?a=1&a=2&b=&c=x%20y", auth="Bearer pw")
    assert r.json()["q"] == {"a": "1", "b": "", "c": "x y"}
    assert r.json()["path"] == "/api/info"
    assert env.client.get("/api/info?" + "&".join("k%d=1" % i for i in range(500)), auth="Bearer pw").status == 400


def test_request_headers_are_case_insensitive(env):
    r = env.client.get("/api/info", auth="Bearer pw", headers={"User-Agent": "tester"})
    assert r.json()["ua"] == "tester"


def test_handler_exception_returns_500_and_server_survives(env, monkeypatch):
    import xbmc
    logged: List[str] = []
    monkeypatch.setattr(xbmc, "log", lambda msg, level=0: logged.append(msg))
    r = env.client.get("/api/boom", auth="Bearer pw")
    assert r.status == 500 and r.error_code() == "internal"
    text = r.body.decode()
    assert "secret" not in text and "Traceback" not in text and ".py" not in text and "/home" not in text
    assert any("Traceback" in m and "secret internal detail" in m for m in logged)
    assert env.client.get("/api/ping", auth="Bearer pw").status == 200


def test_http_error_from_handler(env):
    r = env.client.get("/api/teapot", auth="Bearer pw")
    assert r.status == 418 and r.json() == {"error": {"code": "teapot", "message": "short and stout"}}


def test_http_server_level_errors_are_json(env):
    for raw in (b"TRACE / HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n", b"GET /" + b"a" * 70000 + b" HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n", b"garbage\r\n\r\n"):
        out = raw_exchange(env.port, raw)
        head, _, body = out.partition(b"\r\n\r\n")
        if raw.startswith(b"garbage"):  # an HTTP/0.9 style request line gets a bare body, no status line
            assert json.loads(out)["error"]["code"] == "bad_request"
            continue
        assert status_of(out) in (400, 414, 501), head
        assert b"application/json" in head and json.loads(body)["error"]["code"]
    out = raw_exchange(env.port, b"GET / HTTP/1.1\r\nHost: 127.0.0.1\r\n" + b"X-Pad: 1\r\n" * 150 + b"\r\n")
    assert status_of(out) == 431 and json.loads(out.partition(b"\r\n\r\n")[2])["error"]["code"]
    assert env.client.get("/api/ping", auth="Bearer pw").status == 200


def test_204_has_no_body(env):
    conn = http.client.HTTPConnection("127.0.0.1", env.port, timeout=5)
    try:
        conn.request("GET", "/api/nocontent", headers={"Authorization": "Bearer pw"})
        r = conn.getresponse()
        assert r.status == 204 and r.read() == b"" and r.getheader("Content-Length") is None
        conn.request("GET", "/api/ping", headers={"Authorization": "Bearer pw"})  # same connection still in sync
        assert conn.getresponse().status == 200
    finally:
        conn.close()


def test_response_header_injection_is_neutralised(env):
    r = env.client.get("/api/headers", auth="Bearer pw")
    assert r.status == 200 and r.header("Injected") is None and "yes" in r.header("X-Custom")


# ---------------------------------------------------------------- response headers

def test_security_headers_on_json(env):
    for r in (env.client.get("/api/ping", auth="Bearer pw"), env.client.get("/api/ping"), env.client.get("/api/nothing")):
        assert r.header("X-Content-Type-Options") == "nosniff"
        assert r.header("Cache-Control") == "no-store"
        assert r.header("Content-Type").startswith("application/json")
        assert r.header("Content-Security-Policy") is None
    assert "Python" not in (env.client.get("/api/ping").header("Server") or "")


def test_security_headers_on_html_and_static(env):
    for r in (env.client.get("/"), env.client.get("/api/html", auth="Bearer pw")):
        assert r.header("Content-Type") == "text/html; charset=utf-8"
        assert r.header("Content-Security-Policy") == (
            "default-src 'self'; img-src 'self' data: blob:; media-src 'self' blob:; style-src 'self'; script-src 'self'; frame-ancestors 'none'; "
            "base-uri 'none'; form-action 'self'; object-src 'none'")
        assert r.header("X-Frame-Options") == "DENY"
        assert r.header("Referrer-Policy") == "no-referrer"
        assert r.header("X-Content-Type-Options") == "nosniff"
    assert env.client.get("/").header("Cache-Control") == "no-cache"
    js = env.client.get("/js/app.js")
    assert js.header("Cache-Control") == "no-cache" and js.header("Content-Security-Policy") is None and js.header("X-Content-Type-Options") == "nosniff"


def test_secrets_never_logged(make_env, monkeypatch):
    import xbmc
    logged: List[str] = []
    monkeypatch.setattr(xbmc, "log", lambda msg, level=0: logged.append(str(msg)))
    e = make_env(password="hunter2-secret")
    cookie = e.client.login("hunter2-secret")
    e.client.get("/api/ping", cookie=cookie)
    e.client.get("/api/ping", auth="Bearer hunter2-secret")
    e.client.get("/api/ping", auth="Bearer wrong-guess-123")
    e.client.post_json("/api/login", {"password": "wrong-guess-456"})
    e.client.get("/api/boom", auth="Bearer hunter2-secret")
    blob = "\n".join(logged)
    token = cookie.split("=", 1)[1]
    for secret in ("hunter2-secret", token, "wrong-guess-123", "wrong-guess-456"):
        assert secret not in blob


# ---------------------------------------------------------------- static + builtin

def test_static_files_public_and_traversal_blocked(env):
    r = env.client.get("/")
    assert r.status == 200 and b"<title>t</title>" in r.body
    assert env.client.get("/js/app.js").header("Content-Type").startswith("text/javascript")
    for p in ["/../../etc/passwd", "/%2e%2e/%2e%2e/etc/passwd", "/..%2f..%2fetc/passwd", "/js/../../etc/passwd", "/%2e%2e%5c%2e%2e%5cetc/passwd",
              "/js/%2e%2e/%2e%2e/outside/secret.txt", "/%252e%252e/etc/passwd", "/js%00.js", "/js/app.js%00.png", "//etc/passwd", "/c:/windows/win.ini"]:
        assert env.client.get(p).status == 404, p


def test_static_symlink_escape_blocked(env):
    assert env.client.get("/escape/secret.txt").status == 404
    assert env.client.get("/link.txt").status == 404
    assert env.client.get("/escape/").status == 404
    assert env.client.get("/inner-link.js").status == 200  # a link that stays inside the root is fine


def test_static_misc(env):
    assert env.client.get("/missing.js").status == 404
    assert env.client.get("/js").status == 404  # directory without index.html
    assert env.client.get("/js/").status == 404
    assert env.client.get("/sub").body == b"<p>sub</p>"
    assert env.client.get("/.hidden").status == 404
    assert env.client.get("/index.html?x=1").status == 200
    assert env.client.get("/api/unknown-static.js").status == 404  # /api/ never falls through to static
    assert env.client.get("/api").status == 404
    r = env.client.request("POST", "/", body=b"{}")
    assert r.status == 405 and r.header("Allow") == "GET, HEAD"


def test_static_mime_types(env):
    expected = {
        "/": "text/html; charset=utf-8", "/js/app.js": "text/javascript", "/css/app.css": "text/css", "/data.json": "application/json",
        "/pic.png": "image/png", "/logo.svg": "image/svg+xml", "/font.woff2": "font/woff2", "/blob.xyz": "application/octet-stream",
    }
    for path, mime in expected.items():
        r = env.client.get(path)
        assert r.status == 200 and r.header("Content-Type").split(";")[0] == mime.split(";")[0], path
    assert env.client.get("/").header("Content-Type") == "text/html; charset=utf-8"


def test_builtin_route_serves_media_and_blocks_traversal(env):
    r = env.client.get("/builtin/digits/thin/0.png")
    assert r.status == 200 and r.header("Content-Type") == "image/png" and r.body.startswith(b"\x89PNG")
    assert env.client.get("/builtin/black.png").status == 200
    for p in ["/builtin/../../etc/passwd", "/builtin/%2e%2e/%2e%2e/etc/passwd", "/builtin/..%2f..%2fetc/passwd", "/builtin/digits/..%2f..%2f..%2fetc/passwd",
              "/builtin/", "/builtin", "/builtin/digits", "/builtin/missing.png", "/builtin/digits/thin/%2e%2e/thin/0.png"]:
        assert env.client.get(p).status == 404, p
    r = env.client.request("POST", "/builtin/black.png", body=b"")
    assert r.status == 405 and r.header("Allow") == "GET, HEAD"


def test_builtin_only_png_regular_files(make_env):
    e = make_env()
    srv_root = os.path.dirname(e.web_root)
    e.server.stop()
    e2 = make_env(builtin_root=os.path.join(srv_root, "builtin"))
    assert e2.client.get("/builtin/digits/0.png").status == 200
    assert e2.client.get("/builtin/notes.txt").status == 404
    assert e2.client.get("/builtin/pic.PNG").status == 200  # case-insensitive extension


def test_head_requests(env):
    r = env.client.request("HEAD", "/js/app.js")
    assert r.status == 200 and r.body == b"" and r.header("Content-Length") == str(len("console.log('hi');")) and r.header("Content-Type").startswith("text/javascript")
    r = env.client.request("HEAD", "/api/test-file", auth="Bearer pw")
    assert r.status == 200 and r.body == b"" and r.header("Content-Length") == str(FILE_SIZE) and r.header("Accept-Ranges") == "bytes"
    r = env.client.request("HEAD", "/api/ping", auth="Bearer pw")
    assert r.status == 200 and r.body == b"" and int(r.header("Content-Length")) > 0
    r = env.client.request("HEAD", "/api/ping")
    assert r.status == 401 and r.body == b""
    r = env.client.request("HEAD", "/api/nothing", auth="Bearer pw")
    assert r.status == 404 and r.body == b""
    assert env.client.request("HEAD", "/api/echo", auth="Bearer pw").status == 405  # POST-only route
    # connection stays usable after HEAD
    conn = http.client.HTTPConnection("127.0.0.1", env.port, timeout=5)
    try:
        conn.request("HEAD", "/js/app.js")
        conn.getresponse().read()
        conn.request("GET", "/js/app.js")
        assert conn.getresponse().read() == b"console.log('hi');"
    finally:
        conn.close()


# ---------------------------------------------------------------- file responses and ranges

def get_range(env, value, **kw):
    return env.client.get("/api/test-file", auth="Bearer pw", headers={"Range": value}, **kw)


def test_file_response_full(env):
    r = env.client.get("/api/test-file", auth="Bearer pw")
    assert r.status == 200 and r.body == FILE_BYTES and r.header("Accept-Ranges") == "bytes"
    assert r.header("Content-Length") == str(FILE_SIZE) and r.header("Content-Type") == "audio/mpeg"
    assert r.header("X-Content-Type-Options") == "nosniff" and r.header("Cache-Control") == "no-store"


def test_file_range_requests(env):
    r = get_range(env, "bytes=0-99")
    assert r.status == 206 and r.header("Content-Range") == "bytes 0-99/%d" % FILE_SIZE and len(r.body) == 100
    assert r.body == FILE_BYTES[:100] and r.header("Content-Length") == "100" and r.header("Accept-Ranges") == "bytes"


@pytest.mark.parametrize("value,start,end", [
    ("bytes=900-", 900, 999), ("bytes=-100", 900, 999), ("bytes=-5000", 0, 999), ("bytes=500-99999", 500, 999),
    ("bytes=0-0", 0, 0), ("bytes=999-999", 999, 999), ("bytes=10-19", 10, 19), ("bytes=0-", 0, 999), ("bytes=-1", 999, 999),
    ("BYTES=5-6", 5, 6), ("bytes= 5-6", 5, 6),
])
def test_file_range_variants(env, value, start, end):
    r = get_range(env, value)
    assert r.status == 206, value
    assert r.header("Content-Range") == "bytes %d-%d/%d" % (start, end, FILE_SIZE)
    assert r.body == FILE_BYTES[start:end + 1] and int(r.header("Content-Length")) == end - start + 1


@pytest.mark.parametrize("value", ["bytes=1000-", "bytes=5000-6000", "bytes=-0", "bytes=1000-1000"])
def test_file_range_unsatisfiable_is_416(env, value):
    r = get_range(env, value)
    assert r.status == 416 and r.header("Content-Range") == "bytes */%d" % FILE_SIZE and r.error_code() == "range_not_satisfiable"


@pytest.mark.parametrize("value", ["bytes=0-1,5-6", "bytes=abc", "bytes=5-2", "items=0-5", "bytes=", "bytes=-", "bytes=a-b", "0-5", "bytes=1-2-3", "bytes=--5", "bytes=+1-5"])
def test_file_range_ignored_means_full_200(env, value):
    r = get_range(env, value)
    assert r.status == 200 and r.body == FILE_BYTES and r.header("Content-Range") is None, value


def test_if_range_present_ignores_range(env):
    r = env.client.get("/api/test-file", auth="Bearer pw", headers={"Range": "bytes=0-9", "If-Range": '"etag"'})
    assert r.status == 200 and len(r.body) == FILE_SIZE


def test_range_on_empty_file(tmp_path):
    empty = tmp_path / "empty.bin"
    empty.write_bytes(b"")
    r = Router()
    r.add("GET", "/api/empty", lambda req: Response(file_path=str(empty)))
    srv = ApiServer(host="127.0.0.1", port=0, password=PW, web_root=str(tmp_path), builtin_root=str(tmp_path), router=r)
    srv.start()
    try:
        c = Client(srv.port)
        assert c.get("/api/empty", auth="Bearer pw").body == b""
        resp = c.get("/api/empty", auth="Bearer pw", headers={"Range": "bytes=0-"})
        assert resp.status == 416 and resp.header("Content-Range") == "bytes */0"
    finally:
        srv.stop()


def test_range_on_static_file(env):
    r = env.client.get("/js/app.js", headers={"Range": "bytes=0-6"})
    assert r.status == 206 and r.body == b"console"


def test_missing_file_response_is_404(env):
    r = env.client.get("/api/missing-file", auth="Bearer pw")
    assert r.status == 404 and r.error_code() == "not_found"


def test_large_file_streams_in_bounded_chunks(env, tmp_path, monkeypatch):
    big = tmp_path / "big.bin"
    size = 3 * 1024 * 1024 + 123
    big.write_bytes(os.urandom(size))
    reads: List[int] = []

    class Spy:
        def __init__(self, f):
            self._f = f

        def read(self, n=-1):
            reads.append(n)
            return self._f.read(n)

        def __getattr__(self, name):
            return getattr(self._f, name)

        def __enter__(self):
            self._f.__enter__()
            return self

        def __exit__(self, *a):
            return self._f.__exit__(*a)

    real_open = open
    monkeypatch.setattr(server_module, "open", lambda p, mode="r": Spy(real_open(p, mode)) if str(p) == str(big) else real_open(p, mode), raising=False)
    r = Router()
    r.add("GET", "/api/big", lambda req: Response(file_path=str(big), content_type="application/octet-stream"))
    srv = ApiServer(host="127.0.0.1", port=0, password=PW, web_root=str(tmp_path), builtin_root=str(tmp_path), router=r)
    srv.start()
    try:
        resp = Client(srv.port).get("/api/big", auth="Bearer pw")
        assert resp.status == 200 and resp.body == big.read_bytes()
        assert reads and all(0 < n <= 64 * 1024 for n in reads)
        part = Client(srv.port).get("/api/big", auth="Bearer pw", headers={"Range": "bytes=1000000-2000000"})
        assert part.status == 206 and part.body == big.read_bytes()[1000000:2000001]
    finally:
        srv.stop()


def test_client_disconnect_mid_stream_is_quiet(make_env, tmp_path, monkeypatch):
    import xbmc
    logged: List[tuple] = []
    monkeypatch.setattr(xbmc, "log", lambda msg, level=0: logged.append((level, str(msg))))
    big = tmp_path / "huge.bin"
    big.write_bytes(b"\0" * (12 * 1024 * 1024))
    e = make_env()
    r = Router()
    r.add("GET", "/api/huge", lambda req: Response(file_path=str(big)))
    e.server.stop()
    srv = ApiServer(host="127.0.0.1", port=0, password=PW, web_root=e.web_root, builtin_root=MEDIA_ROOT, router=r)
    srv.start()
    try:
        s = socket.create_connection(("127.0.0.1", srv.port), timeout=3)
        s.sendall(b"GET /api/huge HTTP/1.1\r\nHost: 127.0.0.1\r\nAuthorization: Bearer pw\r\n\r\n")
        assert s.recv(100).startswith(b"HTTP/1.1 200")
        s.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, b"\x01\x00\x00\x00\x00\x00\x00\x00")  # RST on close
        s.close()
        time.sleep(0.3)
        assert Client(srv.port).get("/api/ping", auth="Bearer pw").status == 200
        time.sleep(0.2)
    finally:
        srv.stop()
    import xbmc as _x
    noisy = [m for lvl, m in logged if lvl >= getattr(_x, "LOGWARNING", 3) and "Traceback" in m]
    assert not noisy, noisy


# ---------------------------------------------------------------- stalled connections

def test_stalled_connection_does_not_wedge_server(make_env):
    e = make_env(timeout=0.6)
    stalled = socket.create_connection(("127.0.0.1", e.port), timeout=5)  # sends nothing
    half = socket.create_connection(("127.0.0.1", e.port), timeout=5)
    half.sendall(b"GET /api/ping HTTP/1.1\r\nHost:")  # stalls inside the headers
    t0 = time.time()
    assert e.client.get("/api/ping", auth="Bearer pw").status == 200
    assert time.time() - t0 < 0.5
    body_stall = socket.create_connection(("127.0.0.1", e.port), timeout=5)
    body_stall.sendall(b"POST /api/echo HTTP/1.1\r\nHost: 127.0.0.1\r\nAuthorization: Bearer pw\r\nContent-Length: 100\r\n\r\n{")
    try:
        for s in (stalled, half, body_stall):
            s.settimeout(4)
            deadline = time.time() + 4
            data = b"x"
            while data and time.time() < deadline:
                data = s.recv(4096)  # the server gives up and closes (EOF) after its 0.6 s timeout
            assert data == b"" or data.startswith(b"HTTP/1.1")
    finally:
        for s in (stalled, half, body_stall):
            s.close()


def test_default_timeout_is_30_seconds(tmp_path):
    srv = ApiServer(host="127.0.0.1", port=0, password=PW, web_root=str(tmp_path), builtin_root=str(tmp_path), router=Router())
    assert srv.timeout == 30


def test_concurrent_requests(env):
    results: List[int] = []

    def worker():
        for _ in range(10):
            results.append(env.client.get("/api/ping", auth="Bearer pw").status)

    threads = [threading.Thread(target=worker) for _ in range(6)]
    [t.start() for t in threads]
    [t.join(10) for t in threads]
    assert results == [200] * 60


# ---------------------------------------------------------------- fix round 1: response hygiene

def test_unencodable_bodies_become_a_clean_500(env, monkeypatch):
    import xbmc
    logged: List[str] = []
    monkeypatch.setattr(xbmc, "log", lambda msg, level=0: logged.append(str(msg)))
    conn = http.client.HTTPConnection("127.0.0.1", env.port, timeout=5)
    try:
        for path in ("/api/bad-json", "/api/nan", "/api/bad-type", "/api/bad-status"):
            conn.request("GET", path, headers={"Authorization": "Bearer pw"})
            r = conn.getresponse()
            body = r.read()
            assert r.status == 500, path
            assert json.loads(body) == {"error": {"code": "internal", "message": "Internal server error"}}, path
        # the same keep-alive connection is still in sync
        conn.request("GET", "/api/ping", headers={"Authorization": "Bearer pw"})
        assert conn.getresponse().status == 200
    finally:
        conn.close()
    assert any("Traceback" in m for m in logged)


def test_str_body_is_utf8_text(env):
    r = env.client.get("/api/str-body", auth="Bearer pw")
    assert r.status == 200 and r.body == "h\u00e9llo".encode("utf-8") and r.header("Content-Type") == "text/plain; charset=utf-8"
    r = env.client.get("/api/str-html", auth="Bearer pw")
    assert r.body == b"<b>x</b>" and r.header("Content-Type") == "text/html; charset=utf-8"
    assert r.header("Content-Security-Policy")


@pytest.mark.parametrize("value", ["bytes=" + "9" * 5000 + "-", "bytes=0-" + "9" * 5000, "bytes=" + "1" * 19 + "-", "bytes=-" + "7" * 4300])
def test_huge_range_numbers_are_ignored(env, value):
    r = env.client.get("/js/app.js", headers={"Range": value})
    assert r.status == 200 and r.body == b"console.log('hi');"
    r = get_range(env, value)
    assert r.status == 200 and r.body == FILE_BYTES
    from resources.lib.httpcore import parse_range
    assert parse_range(value, 1000) is None


def test_failure_mid_stream_closes_without_a_second_response(env, tmp_path, monkeypatch):
    big = tmp_path / "mid.bin"
    big.write_bytes(b"\0" * (1024 * 1024))
    calls = {"n": 0}

    class Boom:
        def __init__(self, f):
            self._f = f

        def read(self, n=-1):
            calls["n"] += 1
            if calls["n"] == 3:
                raise RuntimeError("boom mid-stream")
            return self._f.read(n)

        def __getattr__(self, name):
            return getattr(self._f, name)

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return self._f.close()

    real_open = open
    monkeypatch.setattr(server_module, "open", lambda p, mode="r": Boom(real_open(p, mode)) if str(p) == str(big) else real_open(p, mode), raising=False)
    r = Router()
    r.add("GET", "/api/mid", lambda req: Response(file_path=str(big)))
    srv = ApiServer(host="127.0.0.1", port=0, password=PW, web_root=str(tmp_path), builtin_root=str(tmp_path), router=r, poll_interval=0.01)
    srv.start()
    try:
        raw = raw_exchange(srv.port, b"GET /api/mid HTTP/1.1\r\nHost: 127.0.0.1\r\nAuthorization: Bearer pw\r\n\r\n")
        assert raw.count(b"HTTP/1.1 ") == 1 and status_of(raw) == 200 and b"internal" not in raw
        assert len(raw.partition(b"\r\n\r\n")[2]) < 1024 * 1024
        assert Client(srv.port).get("/api/ping", auth="Bearer pw").status == 200
    finally:
        srv.stop()


# ---------------------------------------------------------------- fix round 1: connection cap and deadlines

def _handler_threads(before):
    return [t for t in threading.enumerate() if t not in before and t.is_alive() and t.name != "alarmclock-http"]


def _eventually(predicate, timeout=3.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return predicate()


def test_connection_cap_limits_handler_threads(make_env):
    before = set(threading.enumerate())
    e = make_env(max_connections=4, timeout=10)
    socks = []
    try:
        for _ in range(12):
            socks.append(socket.create_connection(("127.0.0.1", e.port), timeout=3))  # idle: nothing sent
        time.sleep(0.3)
        assert len(_handler_threads(before)) <= 4
        # the excess connections were closed by the server, the first ones are held open
        closed = 0
        for sk in socks:
            sk.settimeout(0.2)
            try:
                data = sk.recv(4096)         # an over-cap peer may get a 503 first, then the close
                while data:
                    assert data.startswith(b"HTTP/1.1 503"), data
                    data = sk.recv(4096)
                closed += 1
            except socket.timeout:
                pass
            except OSError:
                closed += 1
        assert closed >= 12 - 4
        assert len(_handler_threads(before)) <= 4
        for sk in socks:
            sk.close()
        socks = []

        def serves():
            try:
                return e.client.get("/api/ping", auth="Bearer pw").status == 200
            except (OSError, http.client.HTTPException):
                return False
        assert _eventually(serves)  # slots come back once the idle clients are gone
    finally:
        for sk in socks:
            sk.close()


def test_connection_slots_are_released_on_every_path(make_env):
    e = make_env(max_connections=2, timeout=0.3)
    for _ in range(3 * 2 + 4):
        # the client can get its response and reconnect before the handler thread has returned its slot
        assert _eventually(lambda: e.server.active_connections == 0)
        assert e.client.get("/api/ping", auth="Bearer pw").status == 200
        assert _eventually(lambda: e.server.active_connections == 0)
        assert e.client.get("/api/ping").status == 401
        assert _eventually(lambda: e.server.active_connections == 0)
        assert e.client.get("/api/nothing", auth="Bearer pw").status == 404
        assert _eventually(lambda: e.server.active_connections == 0)
        assert e.client.request("POST", "/api/small", body=b"x" * 50, auth="Bearer pw").status == 413
        assert _eventually(lambda: e.server.active_connections == 0)
        assert e.client.get("/api/boom", auth="Bearer pw").status == 500
        assert _eventually(lambda: e.server.active_connections == 0)
        assert e.client.get("/api/bad-json", auth="Bearer pw").status == 500
        assert _eventually(lambda: e.server.active_connections == 0)
        assert e.client.get("/api/test-file", auth="Bearer pw", headers={"Range": "bytes=5000-"}).status == 416
        assert _eventually(lambda: e.server.active_connections == 0)
        raw_exchange(e.port, b"POST /api/echo HTTP/1.1\r\nHost: 127.0.0.1\r\nAuthorization: Bearer pw\r\n\r\n", read_timeout=1)  # 411
        assert _eventually(lambda: e.server.active_connections == 0)
    # timeout path: fill both slots with silent clients, the server's own timeout frees them
    stalled = [socket.create_connection(("127.0.0.1", e.port), timeout=3) for _ in range(2)]
    try:
        for sk in stalled:
            sk.settimeout(3)
            assert sk.recv(1) == b""
    finally:
        for sk in stalled:
            sk.close()
    assert _eventually(lambda: e.client.get("/api/ping", auth="Bearer pw").status == 200)


def test_slot_is_back_before_the_socket_closes(make_env, monkeypatch):
    import socketserver
    e = make_env(max_connections=2)
    httpd = e.server._httpd
    seen = []
    original = socketserver.TCPServer.shutdown_request

    def spy(self, request):
        seen.append(self.active_connections)  # observed at the moment the socket is about to close
        return original(self, request)

    monkeypatch.setattr(socketserver.TCPServer, "shutdown_request", spy)
    assert e.client.get("/api/ping", auth="Bearer pw").status == 200
    assert _eventually(lambda: e.server.active_connections == 0)
    assert seen and seen[-1] == 0
    assert httpd.active_connections == 0
    # a second release of the same request must not hand out an extra slot
    httpd._release(object())
    assert httpd._slots.acquire(blocking=False) and httpd._slots.acquire(blocking=False)
    assert not httpd._slots.acquire(blocking=False)


def test_slot_released_when_the_thread_cannot_start(make_env, monkeypatch):
    e = make_env(max_connections=1)
    httpd = e.server._httpd
    original = threading.Thread.start
    state = {"fail": True}

    def flaky(self):
        if state["fail"] and "process_request_thread" in repr(getattr(self, "_target", None)):
            state["fail"] = False
            raise RuntimeError("can't start new thread")
        return original(self)

    monkeypatch.setattr(threading.Thread, "start", flaky)
    try:
        e.client.get("/api/ping", auth="Bearer pw")
    except (OSError, http.client.HTTPException):
        pass
    assert not state["fail"], "the thread start failure was not triggered"
    assert _eventually(lambda: e.client.get("/api/ping", auth="Bearer pw").status == 200)
    assert _eventually(lambda: httpd._slots.acquire(blocking=False))  # the slot is free again (handler thread finished)
    assert not httpd._slots.acquire(blocking=False)  # and there is exactly one
    httpd._slots.release()


def _drip(port, prefix, chunk_for, limit=60):
    """Send `prefix`, then one small chunk every ~0.1 s until the server closes the connection; return seconds taken."""
    s = socket.create_connection(("127.0.0.1", port), timeout=5)
    started = time.time()
    end = None
    try:
        s.sendall(prefix)
        for i in range(limit):
            try:
                s.sendall(chunk_for(i))
            except OSError:
                end = time.time()
                break
            s.settimeout(0.1)
            try:
                if s.recv(1) == b"":
                    end = time.time()
                    break
            except socket.timeout:
                pass
            except OSError:
                end = time.time()
                break
    finally:
        s.close()
    return None if end is None else end - started


def test_drip_feeding_headers_is_cut_at_the_header_deadline(make_env):
    e = make_env(timeout=5, header_deadline=0.6)
    took = _drip(e.port, b"GET /api/ping HTTP/1.1\r\n", lambda i: b"X-Drip-%d: 1\r\n" % i)
    assert took is not None and took < 3.5
    assert e.client.get("/api/ping", auth="Bearer pw").status == 200


def test_drip_inside_one_header_line_is_cut(make_env):
    e = make_env(timeout=5, header_deadline=0.5)
    took = _drip(e.port, b"GET /api/ping HTTP/1.1\r\nX-Long: ", lambda i: b"a")
    assert took is not None and took < 3.5


def test_idle_keepalive_is_not_cut_by_the_header_deadline(make_env):
    e = make_env(timeout=5, header_deadline=0.4)
    conn = http.client.HTTPConnection("127.0.0.1", e.port, timeout=5)
    try:
        conn.request("GET", "/api/ping", headers={"Authorization": "Bearer pw"})
        assert conn.getresponse().read()
        time.sleep(0.9)  # idle longer than the header deadline, shorter than the idle timeout
        conn.request("GET", "/api/ping", headers={"Authorization": "Bearer pw"})
        assert conn.getresponse().status == 200
    finally:
        conn.close()


def test_drip_feeding_a_body_is_cut_at_the_body_deadline(make_env):
    e = make_env(timeout=5, body_deadline=0.6)
    prefix = b"PUT /api/upload HTTP/1.1\r\nHost: 127.0.0.1\r\nAuthorization: Bearer pw\r\nContent-Length: 100000\r\n\r\n"
    took = _drip(e.port, prefix, lambda i: b"z")
    assert took is not None and took < 3.5
    assert e.client.get("/api/ping", auth="Bearer pw").status == 200
    big = b"q" * (2 * 1024 * 1024)  # a normal upload inside the deadline is unaffected
    assert e.client.request("PUT", "/api/upload", body=big, auth="Bearer pw").json() == {"n": len(big)}


def test_non_lan_peer_is_dropped_at_accept_without_a_thread(make_env):
    before = set(threading.enumerate())
    e = make_env(max_connections=3)
    httpd = e.server._httpd
    assert httpd.verify_request(None, ("127.0.0.1", 1)) and httpd.verify_request(None, ("::1", 1, 0, 0))
    assert not httpd.verify_request(None, ("8.8.8.8", 1)) and not httpd.verify_request(None, ("2001:4860:4860::8888", 1, 0, 0))
    ours, theirs = socket.socketpair()
    theirs.settimeout(3)
    real_get_request = httpd.get_request
    httpd.get_request = lambda: (ours, ("8.8.8.8", 4444))  # type: ignore[assignment]
    try:
        httpd._handle_request_noblock()
    finally:
        httpd.get_request = real_get_request  # type: ignore[assignment]
    assert theirs.recv(10) == b""  # closed, nothing answered
    theirs.close()
    assert not _handler_threads(before)
    for _ in range(3):
        assert httpd._slots.acquire(blocking=False)  # the dropped peer never took a slot
    for _ in range(3):
        httpd._slots.release()


# ---------------------------------------------------------------- first-byte timeout, per-IP cap, 503 on overflow

def _read_to_eof(sock, timeout=3.0):
    """Everything the server sends until it closes the connection (None when it does not close within `timeout`)."""
    sock.settimeout(timeout)
    out = b""
    try:
        while True:
            chunk = sock.recv(4096)
            if not chunk:
                return out
            out += chunk
    except socket.timeout:
        return None
    except ConnectionResetError:
        return out


PING = b"GET /api/ping HTTP/1.1\r\nHost: 127.0.0.1\r\nAuthorization: Bearer pw\r\n\r\n"


def test_an_idle_connection_is_closed_at_the_first_byte_timeout_while_an_active_one_is_served(make_env):
    e = make_env(timeout=5, first_byte_timeout=0.25, max_connections=4)
    idle = socket.create_connection(("127.0.0.1", e.port), timeout=3)
    try:
        assert e.client.get("/api/ping", auth="Bearer pw").status == 200      # a second connection is served meanwhile
        assert _read_to_eof(idle) == b""                                      # closed by the server, nothing answered
    finally:
        idle.close()
    assert _eventually(lambda: e.server.active_connections == 0)


def test_an_idle_keepalive_connection_is_closed_at_the_first_byte_timeout(make_env):
    e = make_env(timeout=5, first_byte_timeout=0.25)
    s = socket.create_connection(("127.0.0.1", e.port), timeout=3)
    try:
        s.sendall(PING)
        s.settimeout(3)
        raw = b""
        while b"\r\n\r\n" not in raw:                    # the whole first response: headers, then Content-Length bytes
            chunk = s.recv(4096)
            assert chunk, "closed before answering"
            raw += chunk
        head, _, body = raw.partition(b"\r\n\r\n")
        assert head.startswith(b"HTTP/1.1 200")
        length = int([l.split(b":")[1] for l in head.lower().split(b"\r\n") if l.startswith(b"content-length:")][0])
        while len(body) < length:
            chunk = s.recv(4096)
            assert chunk, "closed mid-body"
            body += chunk
        assert _read_to_eof(s) == b""                       # only now: the idle keep-alive connection is closed
    finally:
        s.close()


def test_the_first_byte_timeout_does_not_limit_a_request_that_has_started(make_env):
    e = make_env(timeout=5, first_byte_timeout=0.2, header_deadline=5)
    s = socket.create_connection(("127.0.0.1", e.port), timeout=3)
    try:
        s.sendall(PING[:12])                       # the first byte arrived: the 10 s style header deadline applies, not this
        time.sleep(0.45)
        s.sendall(PING[12:])
        s.settimeout(3)
        assert s.recv(4096).startswith(b"HTTP/1.1 200")
    finally:
        s.close()


def test_first_byte_timeout_defaults_and_header_reader_unit():
    from resources.lib.httpcore import HeaderReader
    from resources.lib.server import DEFAULT_FIRST_BYTE_TIMEOUT, DEFAULT_MAX_CONNECTIONS_PER_IP
    assert DEFAULT_FIRST_BYTE_TIMEOUT == 10.0 and DEFAULT_MAX_CONNECTIONS_PER_IP == 16

    class Sock:
        def __init__(self):
            self.timeouts = []

        def settimeout(self, value):
            self.timeouts.append(value)

    sock = Sock()
    reader = HeaderReader(io.BufferedReader(io.BytesIO(b"GET / HTTP/1.1\r\n\r\n")), sock, idle=30.0, deadline=10.0, first_byte=10.0)
    reader.begin_request()
    assert sock.timeouts[-1] == 10.0                 # the wait for the first byte
    assert reader.readline() == b"GET / HTTP/1.1\r\n"
    reader.end_headers()
    assert sock.timeouts[-1] == 30.0                 # back to the per-receive idle timeout
    assert HeaderReader(io.BytesIO(b""), Sock(), idle=2.0, deadline=10.0, first_byte=10.0)._first == 2.0   # never above idle
    assert HeaderReader(io.BytesIO(b""), Sock(), idle=2.0, deadline=10.0)._first == 2.0


def _hold(port, count):
    return [socket.create_connection(("127.0.0.1", port), timeout=3) for _ in range(count)]


def _close_all(socks):
    for sk in socks:
        sk.close()


def test_the_per_ip_cap_is_enforced_per_address_and_every_slot_comes_back(make_env, monkeypatch):
    e = make_env(max_connections=4, max_connections_per_ip=2, timeout=5, first_byte_timeout=5)
    httpd = e.server._httpd
    seen = {"ip": None}
    monkeypatch.setattr(ApiServer, "resolve_client_ip", lambda self, addr: seen["ip"] or str(addr[0]))
    holders = _hold(e.port, 2)
    other = None
    try:
        assert _eventually(lambda: httpd.connections_by_ip == {"127.0.0.1": 2})
        third = socket.create_connection(("127.0.0.1", e.port), timeout=3)
        try:
            raw = _read_to_eof(third)
        finally:
            third.close()
        assert raw is not None and raw.startswith(b"HTTP/1.1 503"), raw      # the same address is over its share ...
        assert httpd.connections_by_ip == {"127.0.0.1": 2}
        seen["ip"] = "10.9.9.9"                                                # ... another address still connects
        other = socket.create_connection(("127.0.0.1", e.port), timeout=3)
        other.sendall(PING)
        other.settimeout(3)
        assert other.recv(4096).startswith(b"HTTP/1.1 200")
        assert httpd.connections_by_ip == {"127.0.0.1": 2, "10.9.9.9": 1}
        seen["ip"] = None
    finally:
        _close_all(holders + ([other] if other else []))
    assert _eventually(lambda: e.server.active_connections == 0 and httpd.connections_by_ip == {})
    for _ in range(3 * 4):                                                     # sequential use of 3x the total capacity
        assert e.client.get("/api/ping", auth="Bearer pw").status == 200
        assert _eventually(lambda: e.server.active_connections == 0)
    assert httpd.connections_by_ip == {} and httpd._keys == {}
    for _ in range(4):
        assert httpd._slots.acquire(blocking=False)
    assert not httpd._slots.acquire(blocking=False)
    for _ in range(4):
        httpd._slots.release()


def test_an_over_cap_connection_gets_a_non_blocking_503_with_retry_after(make_env):
    e = make_env(max_connections=2, timeout=5, first_byte_timeout=5)
    holders = _hold(e.port, 2)
    try:
        assert _eventually(lambda: e.server.active_connections == 2)
        extra = socket.create_connection(("127.0.0.1", e.port), timeout=3)
        try:
            raw = _read_to_eof(extra)
        finally:
            extra.close()
    finally:
        _close_all(holders)
    head, _, body = raw.partition(b"\r\n\r\n")
    lines = head.lower().split(b"\r\n")
    assert lines[0] == b"http/1.1 503 service unavailable"
    assert b"retry-after: 2" in lines and b"connection: close" in lines
    assert b"content-length: %d" % len(body) in lines
    assert json.loads(body.decode())["error"]["code"] == "service_unavailable"
    assert _eventually(lambda: e.client.get("/api/ping", auth="Bearer pw").status == 200)


def test_the_503_can_never_block_or_raise():
    from resources.lib.server import BUSY_RESPONSE, _Server

    class Sock:
        def __init__(self, fail):
            self.fail = fail
            self.sent = []

        def setblocking(self, flag):
            assert flag is False                          # never a blocking send
            if self.fail == "setblocking":
                raise OSError("bad")

        def recv(self, n):
            raise BlockingIOError()

        def send(self, data):
            if self.fail == "send":
                raise BlockingIOError("send buffer full")
            self.sent.append(data)
            return len(data)

    for fail in ("setblocking", "send"):
        _Server._reject_busy(Sock(fail))                  # must not raise
    ok = Sock(None)
    _Server._reject_busy(ok)
    assert ok.sent == [BUSY_RESPONSE]


def test_counters_are_released_when_the_thread_cannot_start(make_env, monkeypatch):
    e = make_env(max_connections=2, max_connections_per_ip=1)
    httpd = e.server._httpd
    original = threading.Thread.start
    state = {"fail": True}

    def flaky(self):
        if state["fail"] and "process_request_thread" in repr(getattr(self, "_target", None)):
            state["fail"] = False
            raise RuntimeError("can't start new thread")
        return original(self)

    monkeypatch.setattr(threading.Thread, "start", flaky)
    try:
        e.client.get("/api/ping", auth="Bearer pw")
    except (OSError, http.client.HTTPException):
        pass
    assert not state["fail"], "the thread start failure was not triggered"
    assert _eventually(lambda: e.client.get("/api/ping", auth="Bearer pw").status == 200)   # the per-IP share of 1 is free again
    assert _eventually(lambda: httpd.connections_by_ip == {} and e.server.active_connections == 0 and httpd._keys == {})


def test_the_per_ip_limit_is_at_least_one(make_env):
    e = make_env(max_connections_per_ip=0)
    assert e.server.max_connections_per_ip == 1
    assert e.client.get("/api/ping", auth="Bearer pw").status == 200


# ---------------------------------------------------------------- fix round 1: rate-limit key, cookies

def test_rate_key_unit():
    from resources.lib.httpcore import rate_key
    assert rate_key("192.168.1.5") == "192.168.1.5"
    assert rate_key("::ffff:192.168.1.5") == "192.168.1.5"
    assert rate_key("fd00::1") == rate_key("fd00::ffff:1:2") == rate_key("fd00:0:0:0:ffff::9") == "fd00::/64"
    assert rate_key("fd00:0:0:1::1") != rate_key("fd00::1")
    assert rate_key("fe80::1%eth0") == rate_key("fe80::5")
    assert rate_key("junk") == "junk"


def test_ipv6_clients_share_the_budget_per_64(make_env, monkeypatch):
    e = make_env()
    addresses = iter(["fd00::1", "fd00::2", "fd00::3", "fd00::dead:beef", "fd00::4", "fd00::5"])
    assigned = {}                      # peer port -> address: one address per connection, however often the seam is asked

    def per_connection(self, addr):
        if addr[1] not in assigned:
            assigned[addr[1]] = next(addresses)
        return assigned[addr[1]]

    monkeypatch.setattr(ApiServer, "resolve_client_ip", per_connection)
    codes = [e.client.post_json("/api/login", {"password": "bad"}).status for _ in range(6)]
    assert codes == [401] * 5 + [429]
    monkeypatch.setattr(ApiServer, "resolve_client_ip", lambda self, addr: "fd00:0:0:1::7")  # another /64
    assert e.client.post_json("/api/login", {"password": "bad"}).status == 401
    monkeypatch.setattr(ApiServer, "resolve_client_ip", lambda self, addr: "::ffff:192.168.1.9")  # IPv4-mapped: per address
    assert e.client.post_json("/api/login", {"password": "bad"}).status == 401


def test_any_valid_session_cookie_authenticates(env):
    good = env.client.login()
    header = "alarmclock_session=forged1; alarmclock_session=forged2; " + good + "; alarmclock_session=forged3"
    assert env.client.get("/api/ping", cookie=header).status == 200
    assert env.client.get("/api/ping", cookie="alarmclock_session=forged1; alarmclock_session=forged2").status == 401
    r = env.client.request("POST", "/api/logout", body=b"", cookie="alarmclock_session=forged1; " + good)
    assert r.status == 200
    assert env.client.get("/api/ping", cookie=good).status == 401  # logout revoked every session cookie it carried


def test_bind_never_does_a_reverse_dns_lookup(make_env, monkeypatch):
    """HTTPServer.server_bind calls socket.getfqdn, which can block for many seconds on a box with broken DNS."""
    calls = []

    def slow_fqdn(name=""):
        calls.append(name)
        time.sleep(5)
        raise OSError("dns is down")

    monkeypatch.setattr(socket, "getfqdn", slow_fqdn)
    t0 = time.monotonic()
    e = make_env()
    assert time.monotonic() - t0 < 2.0
    assert calls == []
    assert e.server._httpd.server_name == "127.0.0.1" and e.server._httpd.server_port == e.port
    assert e.client.get("/api/ping", auth="Bearer pw").status == 200


# ---------------------------------------------------------------- Host header validation (DNS-rebinding defence)

from resources.lib.httpcore import host_allowed, own_host_names, parse_host, parse_host_list  # noqa: E402


@pytest.mark.parametrize("value,expected", [
    ("127.0.0.1", "127.0.0.1"), ("127.0.0.1:8099", "127.0.0.1"), ("LocalHost", "localhost"), ("localhost:80", "localhost"),
    ("[::1]:8099", "::1"), ("[::1]", "::1"), ("[FE80::0001%25eth0]:80", "fe80::1"), ("::1", "::1"),
    ("Libreelec.LAN.", "libreelec.lan"), ("my_box.local:1", "my_box.local"), ("  evil.com  ", "evil.com"),
    ("a.b-c.d", "a.b-c.d"), ("host:", "host"), ("a" * 63 + ".com", "a" * 63 + ".com"), ("192.168.1.20:65535", "192.168.1.20"),
])
def test_parse_host_accepts_and_normalises(value, expected):
    assert parse_host(value) == expected


@pytest.mark.parametrize("value", [
    "", " ", "\t", "a b", "a\x00b", "a\x01b", "a\tb", "a\r\nb", "a\n", "evil.com/x", "user@host", "host:port", "host:99999",
    "host:80:90", "[::1", "[::1]x", "[::1]:x", "[zzz]", "[]", ":80", "a..b", ".a", "-a.com", "a-.com", "a" * 64 + ".com",
    "x" * 300, "é.com", "1.2.3", "1.2.3.4.5", "999.1.1.1", "a,b", "evil.com#", "evil.com?", "a\\b", None, 5, b"a",
])
def test_parse_host_rejects_malformed_values(value):
    assert parse_host(value) is None


def test_parse_host_list_normalises_dedupes_and_skips_junk():
    text = "  Libreelec.LAN , ,libreelec.lan,NAS.local:8099,,evil/x,192.168.1.5 ;\tbox.example"
    assert parse_host_list(text) == ["libreelec.lan", "nas.local", "192.168.1.5", "box.example"]
    assert parse_host_list("") == [] and parse_host_list(None) == [] and parse_host_list(" , ;; ") == []


def test_own_host_names_with_and_without_local():
    assert own_host_names("LibreELEC") == {"libreelec", "libreelec.local"}
    assert own_host_names("box.local") == {"box", "box.local"}
    assert own_host_names("") == set() and own_host_names("not a name") == set()


def test_host_allowed_rules():
    assert host_allowed("10.1.2.3") and host_allowed("::1") and host_allowed("8.8.8.8") and host_allowed("localhost")
    assert host_allowed("mybox", own={"mybox"}) and not host_allowed("mybox", own={"other"})
    assert host_allowed("nas.lan", extra=["nas.lan"], own=set()) and not host_allowed("evil.com", extra=["nas.lan"], own=set())


def host_status(client, host, **kw):
    return client.get("/api/ping", auth="Bearer pw", headers={"Host": host}, **kw)


@pytest.mark.parametrize("host", ["127.0.0.1", "127.0.0.1:{port}", "localhost", "LOCALHOST:{port}", "[::1]:{port}", "[::1]",
                                  "192.168.1.20", "10.0.0.5:80", "[fd00::1]:80", "[2001:db8::1]:8099", "8.8.8.8"])
def test_ip_literals_and_localhost_are_accepted(env, host):
    assert host_status(env.client, host.format(port=env.port)).status == 200


def test_the_machines_own_hostname_with_and_without_dot_local(env, monkeypatch):
    monkeypatch.setattr(socket, "gethostname", lambda: "MyBox")
    for host in ("mybox", "MYBOX:8099", "mybox.local", "MyBox.Local:8099", "mybox."):
        assert host_status(env.client, host).status == 200, host
    for host in ("mybox.lan", "mybox.local.evil.com", "other", "xmybox"):
        r = host_status(env.client, host)
        assert r.status == 421 and r.error_code() == "bad_host", host


def test_the_real_hostname_of_this_machine_is_accepted(env):
    real = parse_host(socket.gethostname())
    if real is None:
        pytest.skip("this machine's host name is not a valid Host value")
    assert host_status(env.client, real).status == 200
    assert host_status(env.client, real + ".local").status == 200


def test_extra_names_come_from_the_setting(make_env, monkeypatch):
    monkeypatch.setattr(socket, "gethostname", lambda: "box")
    text = {"value": "  Libreelec.LAN , ,libreelec.lan,NAS.local:8099,,"}
    e = make_env(allowed_hosts=lambda: parse_host_list(text["value"]))
    for host in ("libreelec.lan", "LIBREELEC.LAN:8099", "nas.local", "Nas.Local:1"):
        assert host_status(e.client, host).status == 200, host
    for host in ("evil.com", "libreelec.lan.evil.com", "nas"):
        assert host_status(e.client, host).status == 421, host


def test_extra_names_are_cached_for_five_seconds_then_read_again(make_env):
    reads = []
    state = {"names": ["a.lan"]}

    def names():
        reads.append(1)
        return state["names"]

    e = make_env(allowed_hosts=names)
    assert host_status(e.client, "a.lan").status == 200 and host_status(e.client, "b.lan").status == 421
    assert len(reads) == 1                                  # one read serves both requests
    state["names"] = ["b.lan"]
    e.clock.advance(4.9)
    assert host_status(e.client, "a.lan").status == 200 and len(reads) == 1     # still the cached list
    e.clock.advance(0.2)
    assert host_status(e.client, "a.lan").status == 421 and host_status(e.client, "b.lan").status == 200
    assert len(reads) == 2


def test_a_failing_settings_read_fails_closed_for_the_extra_names_only_and_logs_once(make_env, monkeypatch):
    warnings = []
    monkeypatch.setattr(server_module.log, "warning", lambda fmt, *a: warnings.append(fmt % a))
    state = {"mode": "ok", "reads": 0}

    def names():
        state["reads"] += 1
        if state["mode"] == "boom":
            raise RuntimeError("settings unreadable")
        return ["a.lan"]

    e = make_env(allowed_hosts=names)
    assert host_status(e.client, "a.lan").status == 200
    state["mode"] = "boom"
    e.clock.advance(6)
    r = host_status(e.client, "a.lan")                      # the extra name is refused, not kept from the last good read
    assert r.status == 421 and r.error_code() == "bad_host"
    for builtin in ("127.0.0.1", "localhost", "[::1]"):
        assert host_status(e.client, builtin).status == 200
    reads = state["reads"]
    assert host_status(e.client, "a.lan").status == 421 and state["reads"] == reads    # stamped: not hammered
    e.clock.advance(6)
    assert host_status(e.client, "a.lan").status == 421 and state["reads"] == reads + 1
    e.clock.advance(6)
    assert host_status(e.client, "a.lan").status == 421
    assert len(warnings) == 1 and "allowed host names" in warnings[0] and "settings unreadable" not in warnings[0]
    state["mode"] = "ok"
    e.clock.advance(6)
    assert host_status(e.client, "a.lan").status == 200     # recovers when the read works again
    state["mode"] = "boom"
    e.clock.advance(6)
    assert host_status(e.client, "a.lan").status == 421
    assert len(warnings) == 2                               # logged again after a recovery


def test_the_extra_names_are_deduplicated_capped_and_bounded(make_env, monkeypatch):
    from resources.lib.httpcore import MAX_EXTRA_HOSTS, parse_host_list
    assert MAX_EXTRA_HOSTS == 64
    warnings = []
    monkeypatch.setattr(server_module.log, "warning", lambda fmt, *a: warnings.append(fmt % a))
    many = ["host%d.lan" % i for i in range(20000)]
    started = time.monotonic()
    listed = parse_host_list(", ".join(many))
    assert listed == many[:64] and time.monotonic() - started < 2.0
    assert parse_host_list(", ".join(many), limit=65) == many[:65]
    assert parse_host_list(" ".join(["Dup.lan", "dup.LAN", "dup.lan:80"] * 5000)) == ["dup.lan"]
    assert parse_host_list("a" * 254 + ".lan, ok.lan") == ["ok.lan"]          # an over-long entry is skipped
    e = make_env(allowed_hosts=lambda: many)
    assert host_status(e.client, "host0.lan").status == 200 and host_status(e.client, "host63.lan").status == 200
    assert host_status(e.client, "host64.lan").status == 421 and host_status(e.client, "host19999.lan").status == 421
    assert len(e.server.extra_hosts()) == 64
    assert len(warnings) == 1 and "64" in warnings[0]
    e.clock.advance(6)
    assert host_status(e.client, "host0.lan").status == 200 and len(warnings) == 1     # warned once, not on every refresh
    dups = make_env(allowed_hosts=lambda: ["Dup.lan", "dup.lan", "dup.lan:80", None, 5, "", "x" * 300] * 5000)
    assert dups.server.extra_hosts() == frozenset({"dup.lan"})
    assert host_status(dups.client, "dup.lan").status == 200


def test_host_allowed_accepts_prebuilt_frozensets():
    assert host_allowed("a.lan", frozenset({"a.lan"}), frozenset()) and not host_allowed("b.lan", frozenset({"a.lan"}), frozenset())
    assert host_allowed("a.lan", iter(["a.lan"]), own=iter([]))


def test_an_unknown_host_is_421_before_auth_routing_and_static_files(env):
    for path, kw in (("/api/ping", {}), ("/api/ping", {"auth": "Bearer wrong"}), ("/api/nothing", {}), ("/", {}),
                     ("/js/app.js", {}), ("/builtin/black.png", {}), ("/api/test-file", {"auth": "Bearer pw"})):
        r = env.client.get(path, headers={"Host": "evil.example.com"}, **kw)
        assert r.status == 421, (path, r.status)
        assert r.error_code() == "bad_host" and r.header("Connection") == "close"
        assert "bad_host" in r.body.decode() and "Set-Cookie" not in r.headers
    for method in ("POST", "PUT", "PATCH", "DELETE"):
        assert env.client.request(method, "/api/mutate", body=b"{}", auth="Bearer pw", headers={"Host": "evil.example.com"}).status == 421
    assert env.client.request("HEAD", "/", headers={"Host": "evil.example.com"}).status == 421
    assert env.client.get("/", headers={"Host": "127.0.0.1"}).status == 200           # the same paths work with a good Host
    assert env.client.get("/js/app.js").status == 200 and env.client.get("/builtin/black.png").status == 200


def test_an_unknown_host_has_no_auth_or_route_side_effects(tmp_path):
    calls = []
    router = Router()
    router.add("POST", "/api/side", lambda req: (calls.append(req.path), Response(body={"ok": True}))[1])
    (tmp_path / "index.html").write_text("<p>x</p>")
    srv = ApiServer(host="127.0.0.1", port=0, password=PW, web_root=str(tmp_path), builtin_root=str(tmp_path), router=router,
                    poll_interval=0.01)
    srv.start()
    try:
        client = Client(srv.port)
        for _ in range(8):                                    # more than the 5 failed-login budget
            r = client.request("POST", "/api/side", body=b"{}", auth="Bearer not-the-password", headers={"Host": "evil.com"})
            assert r.status == 421
        r = client.post_json("/api/login", {"password": "wrong"}, headers={"Host": "evil.com"})
        assert r.status == 421
        assert client.request("POST", "/api/side", body=b"{}", auth="Bearer " + PW, headers={"Host": "evil.com"}).status == 421
        assert calls == []                                    # the handler never ran
        ok = client.post_json("/api/login", {"password": PW}, headers={"Host": "evil.com"})
        assert ok.status == 421 and ok.header("Set-Cookie") is None
        assert client.request("POST", "/api/side", body=b"{}", auth="Bearer " + PW).status == 200   # and nobody was locked out
        assert calls == ["/api/side"]
    finally:
        srv.stop()


def test_an_evil_name_with_a_valid_session_cookie_is_still_refused(env):
    cookie = env.client.login()
    assert env.client.get("/api/ping", cookie=cookie).status == 200
    r = env.client.get("/api/ping", cookie=cookie, headers={"Host": "evil.com"})
    assert r.status == 421 and r.error_code() == "bad_host"
    r = env.client.request("POST", "/api/mutate", body=b"{}", cookie=cookie, headers={"Host": "evil.com", "Origin": "http://evil.com"})
    assert r.status == 421                                    # not even the (matching) Origin check is reached
    assert env.client.get("/api/ping", cookie=cookie).status == 200      # the session itself is untouched


def test_the_host_check_comes_after_the_lan_check(env, monkeypatch):
    monkeypatch.setattr(ApiServer, "resolve_client_ip", lambda self, addr: "8.8.8.8")
    r = env.client.get("/api/ping", auth="Bearer pw", headers={"Host": "evil.com"})
    assert r.status == 403 and r.error_code() == "forbidden"


def test_a_port_is_stripped_and_a_bad_port_is_a_400(env):
    assert host_status(env.client, "127.0.0.1:1").status == 200
    assert host_status(env.client, "localhost:65535").status == 200
    assert host_status(env.client, "evil.com:8099").status == 421
    for host in ("localhost:abc", "localhost:99999", "localhost:1:2", "[::1]:x", "[::1"):
        r = host_status(env.client, host)
        assert r.status == 400 and r.error_code() == "bad_request", host


def raw_request(port, head: bytes):
    return raw_exchange(port, head, read_timeout=1.0)


def test_odd_host_values_are_400_or_421(env):
    def get(*host_lines, version=b"HTTP/1.1"):
        return raw_request(env.port, b"GET /api/ping " + version + b"\r\n" + b"".join(host_lines) + b"Authorization: Bearer pw\r\n\r\n")

    good, evil = b"Host: 127.0.0.1\r\n", b"Host: evil.com\r\n"
    assert status_of(get(good, evil)) == 400                  # two Host headers, even when the first is fine
    assert status_of(get(evil, good)) == 400
    assert status_of(get(b"Host: 127.0.0.1\r\n", b"host: 127.0.0.1\r\n")) == 400
    assert status_of(get(b"Host: a\x01b\r\n")) == 400
    assert status_of(get(b"Host: a\x00b\r\n")) == 400
    assert status_of(get(b"Host: " + b"a" * 300 + b"\r\n")) == 400
    assert status_of(get(b"Host: " + b"a." * 200 + b"com\r\n")) == 400
    assert status_of(get(b"Host: evil.com/..\r\n")) == 400
    assert status_of(get(b"Host: 127.0.0.1@evil.com\r\n")) == 400
    assert status_of(get(b"Host:\r\n")) == 400
    assert status_of(get(b"Host: 127.0.0.1\r\n evil.com\r\n")) == 400      # an obsolete folded value
    assert status_of(get(b"Host: evil.com\r\n")) == 421
    assert status_of(get()) == 400                            # HTTP/1.1 requires a Host
    for raw in (get(good, evil), get(b"Host: a\x01b\r\n"), get()):
        assert b"bad_request" in raw and b"Connection: close" in raw


def test_http_1_0_may_omit_the_host_header_but_not_lie_about_it(env):
    def old(*host_lines):
        return raw_request(env.port, b"GET /api/ping HTTP/1.0\r\n" + b"".join(host_lines) + b"Authorization: Bearer pw\r\n\r\n")

    assert status_of(old()) == 200
    assert status_of(old(b"Host: 127.0.0.1\r\n")) == 200
    assert status_of(old(b"Host: evil.com\r\n")) == 421
    assert status_of(old(b"Host: a\x01b\r\n")) == 400



# ---------------------------------------------------------------- final security review (R2)

def make_bare_server(tmp_path, clock=None, password=PW, **kw):
    """An ApiServer that is never started: for the checks that need no socket."""
    return ApiServer(host="127.0.0.1", port=0, password=password, web_root=str(tmp_path), builtin_root=str(tmp_path),
                     router=Router(), clock=clock or Clock(), **kw)


def test_body_deadline_scales_with_the_routes_max_body(tmp_path):
    srv = make_bare_server(tmp_path, body_deadline=300)
    assert srv.body_deadline_for(server_module.LOGIN_MAX_BODY) == pytest.approx(10 + 4096 / 50_000)
    assert srv.body_deadline_for(64 * 1024) == pytest.approx(10 + 65536 / 50_000)
    assert srv.body_deadline_for(5 * 1024 * 1024) == pytest.approx(10 + 5 * 1024 * 1024 / 50_000)   # an image upload
    assert srv.body_deadline_for(20 * 1024 * 1024) == 300                                         # a sound keeps the ceiling
    assert make_bare_server(tmp_path, body_deadline=5).body_deadline_for(20 * 1024 * 1024) == 5   # never above the ceiling


def test_login_with_a_dripping_body_is_cut_long_before_the_upload_deadline(make_env):
    e = make_env(timeout=5, body_deadline=300, body_deadline_base=0.4)    # login: 0.4 + 4096 / 50000 s
    prefix = (b"POST /api/login HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: application/json\r\n"
              b"Content-Length: 4000\r\n\r\n")
    took = _drip(e.port, prefix, lambda i: b"z")
    assert took is not None and 0.3 <= took < 3.5
    assert e.client.get("/api/ping", auth="Bearer pw").status == 200
    # a route that takes big bodies keeps its long deadline: the same drip is still being waited on after 3.5 s
    big = (b"PUT /api/upload HTTP/1.1\r\nHost: 127.0.0.1\r\nAuthorization: Bearer pw\r\nContent-Length: 4000000\r\n\r\n")
    assert _drip(e.port, big, lambda i: b"z", limit=15) is None


def raw_json_request(port, content_type, path="/api/echo", body=b"{}", token="pw"):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        headers = {"Authorization": "Bearer " + token}
        if content_type is not None:
            headers["Content-Type"] = content_type
        conn.request("POST", path, body=body, headers=headers)
        r = conn.getresponse()
        return r.status, r.read()
    finally:
        conn.close()


@pytest.mark.parametrize("content_type", [None, "text/plain", "application/x-www-form-urlencoded", "multipart/form-data",
                                          "application/jsonx", "text/json", "application/octet-stream", ""])
def test_json_routes_refuse_other_content_types_with_415(env, content_type):
    status, body = raw_json_request(env.port, content_type)
    assert status == 415 and json.loads(body)["error"]["code"] == "unsupported_media_type"
    status, body = raw_json_request(env.port, content_type, path="/api/login", body=b'{"password": "pw"}', token="x")
    assert status == 415 and json.loads(body)["error"]["code"] == "unsupported_media_type"
    assert env.client.get("/api/ping", auth="Bearer pw").status == 200


@pytest.mark.parametrize("content_type", ["application/json", "Application/JSON", "application/json; charset=utf-8",
                                          "application/json;charset=UTF-8", " application/json ; x=y"])
def test_json_routes_accept_json_with_parameters_in_any_case(env, content_type):
    status, body = raw_json_request(env.port, content_type)
    assert status == 200 and json.loads(body) == {"got": {}}


def test_a_415_does_not_read_the_body_and_closes_the_connection(env):
    s = socket.create_connection(("127.0.0.1", env.port), timeout=3)
    try:
        s.sendall(b"POST /api/echo HTTP/1.1\r\nHost: 127.0.0.1\r\nAuthorization: Bearer pw\r\nContent-Type: text/plain\r\n"
                  b"Content-Length: 40\r\n\r\n{")
        data = b""
        while True:
            chunk = s.recv(4096)
            if not chunk:
                break
            data += chunk
        assert status_of(data) == 415 and b"Connection: close" in data
    finally:
        s.close()


def test_the_session_cookie_is_named_alarmclock_session_and_the_old_name_is_not_accepted(env):
    r = env.client.post_json("/api/login", {"password": PW})
    cookie = r.header("Set-Cookie")
    assert cookie.startswith("alarmclock_session=")
    value = cookie.split(";")[0].split("=", 1)[1]
    assert env.client.get("/api/ping", cookie="session=" + value).status == 401
    assert env.client.get("/api/ping", cookie="alarmclock_session=" + value).status == 200


def fail_from(srv, ip, token="wrong"):
    with pytest.raises(HttpError) as caught:
        srv.authenticate({"Authorization": "Bearer " + token}, ip)
    return caught.value.status


def test_a_global_failure_budget_blocks_password_attempts_from_every_address(tmp_path):
    clock = Clock()
    srv = make_bare_server(tmp_path, clock=clock)
    cookie = srv.sessions.create()
    for n in range(30):                                  # thirty different addresses, one failure each: no per-IP limit hit
        assert fail_from(srv, "192.168.1.%d" % (n + 1)) == 401
    assert fail_from(srv, "192.168.2.1") == 429          # a new address is refused now
    assert fail_from(srv, "192.168.2.2", token=PW) == 429  # even the right password is not an oracle
    with pytest.raises(HttpError) as caught:
        srv.authenticate({}, "192.168.2.3")              # no credentials at all stays a plain 401
    assert caught.value.status == 401
    assert srv.authenticate({"Cookie": "alarmclock_session=" + cookie}, "192.168.2.4") == "cookie"
    clock.advance(61)
    assert srv.authenticate({"Authorization": "Bearer " + PW}, "192.168.2.5") == "bearer"


def test_the_global_budget_also_stops_new_logins_but_not_sessions(make_env, monkeypatch):
    clock = Clock()
    e = make_env(clock=clock)
    cookie = e.client.login()
    counter = iter(range(1, 1000))
    seen = {}

    def per_connection(self, addr):
        if addr[1] not in seen:
            seen[addr[1]] = "192.168.7.%d" % next(counter)
        return seen[addr[1]]

    monkeypatch.setattr(ApiServer, "resolve_client_ip", per_connection)
    assert [e.client.post_json("/api/login", {"password": "bad"}).status for _ in range(30)] == [401] * 30
    r = e.client.post_json("/api/login", {"password": "bad"})
    assert r.status == 429 and r.error_code() == "rate_limited" and int(r.header("Retry-After")) >= 1
    assert e.client.post_json("/api/login", {"password": PW}).status == 429
    assert e.client.get("/api/ping", cookie=cookie).status == 200
    clock.advance(61)
    assert e.client.post_json("/api/login", {"password": PW}).status == 200


def test_the_global_budget_is_cleared_by_a_restart(make_env, tmp_path):
    clock = Clock()
    e = make_env(clock=clock, global_login_limit=3)
    for _ in range(3):
        e.server.global_limiter.record_failure(server_module.GLOBAL_KEY)
    assert e.server.global_limiter.retry_after(server_module.GLOBAL_KEY) > 0
    e.server.stop()
    e.server.start()
    assert e.server.global_limiter.retry_after(server_module.GLOBAL_KEY) == 0


UNICODE_PASSWORD = "p\u00e4ssw\u00f6rd-\u00e0"        # latin-1 letters; the UTF-8 form ends in the byte 0xA0 (a no-break space)


def test_a_non_ascii_password_works_as_a_bearer_token_in_both_header_encodings(tmp_path):
    srv = make_bare_server(tmp_path, password=UNICODE_PASSWORD)
    as_utf8_bytes = UNICODE_PASSWORD.encode("utf-8").decode("latin-1")   # what curl or a browser sends, as Python reads it
    assert srv.authenticate({"Authorization": "Bearer " + as_utf8_bytes}, "192.168.1.1") == "bearer"
    assert srv.authenticate({"Authorization": "Bearer  " + as_utf8_bytes + " "}, "192.168.1.1") == "bearer"
    assert srv.authenticate({"Authorization": "Bearer " + UNICODE_PASSWORD}, "192.168.1.2") == "bearer"   # sent as Latin-1
    assert fail_from(srv, "192.168.1.3", token="p\u00e4ssw\u00f6rd-a") == 401
    assert fail_from(srv, "192.168.1.3", token=UNICODE_PASSWORD[:-1]) == 401


def test_a_non_ascii_password_works_as_a_bearer_token_over_http(make_env):
    e = make_env(password=UNICODE_PASSWORD)
    sent = "Bearer " + UNICODE_PASSWORD.encode("utf-8").decode("latin-1")
    assert e.client.get("/api/ping", auth=sent).status == 200
    assert e.client.post_json("/api/login", {"password": UNICODE_PASSWORD}).status == 200

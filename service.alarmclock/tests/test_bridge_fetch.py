"""bridge_fetch against a fake bridge on a loopback port: what is sent, what is accepted, and every way it can fail.

The fake is a real HTTP server (ephemeral port, never a fixed one), so the socket code is exercised for real: deadlines,
slow-drip servers, redirects, oversize bodies, TLS against a plain port, proxy variables, abort. Nothing here talks to the
real bridge or to the network.
"""
from __future__ import annotations

import json
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
import xbmc

from resources.lib import bridge_fetch, bridge_model
from resources.lib.bridge_fetch import ERROR, NOT_MODIFIED, OK, fetch, mask_url

TOKEN = "TOK-s3cret-0123456789abcdef"
ETAG = 'W/"3f9a1c0e5b7d2a64"'
STAMP = "2026-12-02T10:15:04.512Z"
QUICK = 0.6                       # a short deadline for the tests that wait for it to run out


def doc(**over):
    base = {
        "v": 1, "generatedAt": STAMP,
        "sources": {"cli": {"status": "ok", "lastOkAt": STAMP, "code": None}},
        "counts": {"working": 1, "needs_you": 1, "idle": 1, "done": 0, "failed": 0, "stopped": 0, "total": 3},
        "agents": [{"id": "k3J9xQ2mT7wR1vZb8LpN4A", "alias": "Home Server", "source": "cli", "kind": "interactive",
                    "state": "needs_you", "reason": "permission", "since": "2026-12-02T10:11:40.000Z"}],
        "aged": 0, "truncated": False,
    }
    base.update(over)
    return base


class Bridge:
    """A loopback HTTP server. `respond(handler)` is set by each test; `requests` records (method, path, headers)."""

    def __init__(self, family=socket.AF_INET, host="127.0.0.1"):
        self.respond = ok()
        self.requests = []
        self.release = threading.Event()       # set at the end: a handler that waits for it lets go
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def do_GET(self):
                outer.requests.append((self.command, self.path, {k.lower(): v for k, v in self.headers.items()}))
                try:
                    outer.respond(self)
                except OSError:                 # the client gave up and closed the socket
                    pass

        class Server(ThreadingHTTPServer):
            address_family = family
            daemon_threads = True

        self.httpd = Server((host, 0), Handler)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.host_port = ("[%s]:%d" if ":" in host else "%s:%d") % (host, self.port)
        self.url = "http://" + self.host_port

    def close(self):
        self.release.set()
        self.httpd.shutdown()
        self.httpd.server_close()

    def headers_seen(self):
        return [h for _m, _p, h in self.requests]


def reply(status=200, body=b"", headers=None, length=True):
    def route(h):
        h.send_response(status)
        for key, value in (headers or {}).items():
            h.send_header(key, value)
        if length:
            h.send_header("Content-Length", str(len(body)))
        h.end_headers()
        if body:
            h.wfile.write(body)
    return route


def ok(body=None, headers=None, **over):
    data = body if body is not None else json.dumps(doc(**over)).encode()
    merged = {"Content-Type": "application/json; charset=utf-8", "ETag": ETAG, "X-Generated-At": STAMP}
    merged.update(headers or {})
    return reply(200, data, merged)


@pytest.fixture
def bridge():
    server = Bridge()
    yield server
    server.close()


@pytest.fixture
def other():
    server = Bridge()
    yield server
    server.close()


@pytest.fixture
def lines(monkeypatch):
    seen = []
    monkeypatch.setattr(xbmc, "log", lambda msg, level=xbmc.LOGDEBUG: seen.append(msg))
    return seen


def get(server, **kw):
    return fetch(server.url, TOKEN, **kw)


def free_port():
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


# --- a good answer --------------------------------------------------------------------------------------------

def test_a_good_answer_is_parsed_and_the_request_is_exactly_the_documented_one(bridge):
    result = get(bridge)
    assert (result.kind, result.reason, result.http_status) == (OK, None, 200)
    assert result.snapshot.counts["needs_you"] == 1 and result.snapshot.source == "ok"
    assert result.snapshot.agents == [("Home Server", "needs_you")]
    assert result.etag == ETAG and result.generated_at == STAMP and result.elapsed >= 0
    assert len(bridge.requests) == 1
    method, path, headers = bridge.requests[0]
    assert (method, path) == ("GET", "/v1/status")                      # the fixed path, no query string
    assert headers == {"host": bridge.host_port, "authorization": "Bearer " + TOKEN, "accept": "application/json",
                       "accept-encoding": "identity", "user-agent": bridge_fetch.USER_AGENT, "connection": "close"}


def test_the_request_bytes_are_the_documented_ones_with_and_without_a_validator():
    plain = bridge_fetch._request("agents.lan:8787", "tok", None)
    assert plain == (b"GET /v1/status HTTP/1.1\r\nHost: agents.lan:8787\r\nAuthorization: Bearer tok\r\n"
                     b"Accept: application/json\r\nAccept-Encoding: identity\r\n"
                     b"User-Agent: service.alarmclock-claude/1 (Kodi add-on)\r\nConnection: close\r\n\r\n")
    assert bridge_fetch._request("agents.lan", "tok", ETAG).endswith(b"Connection: close\r\nIf-None-Match: " + ETAG.encode() + b"\r\n\r\n")
    assert b"Host: agents.lan\r\n" in bridge_fetch._request("agents.lan", "tok", None)         # no port: none is invented


def test_the_host_header_is_the_host_and_port_of_the_url_as_stored(bridge):
    get(bridge)
    assert bridge.headers_seen()[0]["host"] == "127.0.0.1:%d" % bridge.port
    named = Bridge()
    try:
        fetch("http://localhost:%d" % named.port, TOKEN)                 # tries ::1 and 127.0.0.1 in turn
        assert named.headers_seen()[0]["host"] == "localhost:%d" % named.port
    finally:
        named.close()


def test_an_ipv6_literal_is_sent_in_brackets():
    try:
        server = Bridge(family=socket.AF_INET6, host="::1")
    except OSError:
        pytest.skip("no IPv6 loopback here")
    try:
        result = fetch(server.url, TOKEN)
        assert result.kind == OK and server.headers_seen()[0]["host"] == "[::1]:%d" % server.port
    finally:
        server.close()


def test_the_token_is_in_one_header_and_nowhere_else(bridge):
    get(bridge)
    method, path, headers = bridge.requests[0]
    assert TOKEN not in path and sum(TOKEN in value for value in headers.values()) == 1 and TOKEN in headers["authorization"]


def test_unknown_fields_anywhere_are_ignored(bridge):
    body = doc(future={"a": [1, 2, {"b": None}]})
    body["sources"]["cli"]["extra"] = "x"
    body["sources"]["cloud"] = {"status": "error", "code": "x"}
    body["counts"]["new_state"] = 4
    body["agents"][0]["new_key"] = {"deep": True}
    bridge.respond = ok(json.dumps(body).encode())
    result = get(bridge)
    assert result.kind == OK and result.snapshot.total == 3 and result.snapshot.agents == [("Home Server", "needs_you")]


def test_the_content_type_and_extra_response_headers_do_not_matter(bridge):
    bridge.respond = ok(headers={"Content-Type": "text/plain", "X-Whatever": "1", "Set-Cookie": "a=b"})
    assert get(bridge).kind == OK


def test_a_source_that_is_not_ok_is_still_an_answer_the_caller_interprets(bridge):
    body = doc(agents=[], counts={k: 0 for k in bridge_model.COUNT_KEYS})
    body["sources"]["cli"] = {"status": "error", "lastOkAt": None, "code": "command_not_found"}
    bridge.respond = ok(json.dumps(body).encode())
    result = get(bridge)
    assert result.kind == OK and result.snapshot.source == "error" and result.snapshot.source_code == "command_not_found"


def test_a_bad_etag_in_the_answer_is_dropped_and_a_bad_stamp_falls_back_to_the_body(bridge):
    bridge.respond = ok(body=json.dumps(doc(generatedAt="2026-12-02T10:00:00.000Z")).encode(),
                        headers={"ETag": 'W/"a b"', "X-Generated-At": "garbage; drop"})
    result = get(bridge)
    assert result.etag is None and result.generated_at == "2026-12-02T10:00:00.000Z"
    bridge.respond = ok(headers={"ETag": "no-quotes"})
    assert get(bridge).etag is None


# --- conditional requests -----------------------------------------------------------------------------------------

def test_if_none_match_is_sent_only_with_a_valid_stored_etag(bridge):
    get(bridge, etag=ETAG)
    get(bridge)
    get(bridge, etag='W/"bad etag')
    get(bridge, etag='W/"x"\r\nX-Evil: 1')
    sent = [h.get("if-none-match") for h in bridge.headers_seen()]
    assert sent == [ETAG, None, None, None] and all("x-evil" not in h for h in bridge.headers_seen())


def test_a_304_means_unchanged_and_reads_the_snapshot_time_from_the_header(bridge):
    bridge.respond = reply(304, headers={"ETag": ETAG, "X-Generated-At": "2026-12-02T10:15:09.512Z"}, length=False)
    result = get(bridge, etag=ETAG)
    assert result.kind == NOT_MODIFIED and result.http_status == 304 and result.snapshot is None
    assert result.etag == ETAG and result.generated_at == "2026-12-02T10:15:09.512Z" and result.reason is None


def test_a_304_that_nobody_asked_for_is_a_bad_response(bridge):
    bridge.respond = reply(304, length=False)
    result = get(bridge)
    assert (result.kind, result.reason, result.http_status) == (ERROR, "bad_response", 304)


# --- error statuses -----------------------------------------------------------------------------------------------

@pytest.mark.parametrize("status,reason", [
    (401, "unauthorized"), (403, "forbidden"), (421, "misdirected_host"), (429, "rate_limited"),
    (500, "server_error"), (502, "server_error"), (503, "server_error"), (599, "server_error"),
    (400, "bad_response"), (404, "bad_response"), (405, "bad_response"), (410, "bad_response"), (418, "bad_response"),
    (204, "bad_response"),
])
def test_a_status_is_classified_by_its_number_never_by_its_text(bridge, status, reason):
    body = b'{"v":1,"error":{"code":"internal_error","message":"msg %s"}}' % TOKEN.encode()
    bridge.respond = reply(status, body if status != 204 else b"", length=status != 204)
    result = get(bridge)
    assert (result.kind, result.reason, result.http_status, result.snapshot) == (ERROR, reason, status, None)
    assert TOKEN not in repr(result)                                    # not even a body that echoes it is carried


@pytest.mark.parametrize("header,seconds", [
    ("12", 12), ("1", 1), ("0", 1), ("60", 60), ("61", 60), ("3600", 60), ("999999", 60), (" 7 ", 7),
    ("1234567", None), ("abc", None), ("-5", None), ("1.5", None), ("", None), ("Wed, 21 Oct 2026 07:28:00 GMT", None),
    (None, None),
])
def test_a_429_reports_its_retry_after_bounded_to_a_minute(bridge, header, seconds):
    bridge.respond = reply(429, b'{"v":1,"error":{"code":"rate_limited","message":"x","retryAfterSeconds":12}}',
                           {"Retry-After": header} if header is not None else {})
    result = get(bridge)
    assert result.reason == "rate_limited" and result.http_status == 429 and result.retry_after == seconds


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
def test_a_redirect_is_refused_and_the_token_goes_nowhere_else(bridge, other, status):
    bridge.respond = reply(status, headers={"Location": other.url + "/v1/status"}, length=False)
    result = get(bridge)
    assert (result.kind, result.reason, result.http_status) == (ERROR, "redirect_refused", status)
    assert other.requests == [] and len(bridge.requests) == 1


def test_a_redirect_with_no_location_or_a_relative_one_is_refused_all_the_same(bridge):
    bridge.respond = reply(302, length=False)
    assert get(bridge).reason == "redirect_refused"
    bridge.respond = reply(302, headers={"Location": "/elsewhere"}, length=False)
    assert get(bridge).reason == "redirect_refused" and len(bridge.requests) == 2


# --- bodies: size and shape -------------------------------------------------------------------------------------------

def test_a_declared_length_over_64_kib_is_refused(bridge):
    bridge.respond = reply(200, b"x" * (bridge_fetch.MAX_BODY_BYTES + 1))
    result = get(bridge)
    assert (result.kind, result.reason) == (ERROR, "too_large")


def test_a_body_with_no_length_that_just_keeps_coming_is_cut_off(bridge):
    def endless(h):
        h.send_response(200)
        h.send_header("Transfer-Encoding", "chunked")
        h.end_headers()
        for _ in range(100):
            h.wfile.write(b"2000\r\n" + b"x" * 8192 + b"\r\n")
        h.wfile.write(b"0\r\n\r\n")

    bridge.respond = endless
    assert get(bridge).reason == "too_large"


def test_a_body_that_ends_with_the_connection_is_cut_off_at_the_cap_too(bridge):
    def until_close(h):
        h.send_response(200)
        h.send_header("Connection", "close")
        h.end_headers()
        h.wfile.write(b"x" * 300000)
        h.close_connection = True

    bridge.respond = until_close
    assert get(bridge).reason == "too_large"


def test_a_body_of_exactly_64_kib_is_accepted_and_one_byte_more_is_not(bridge):
    body = json.dumps(doc()).encode()
    exact = body + b" " * (bridge_fetch.MAX_BODY_BYTES - len(body))
    assert len(exact) == 65536
    bridge.respond = ok(exact)
    assert get(bridge).kind == OK
    bridge.respond = ok(exact + b" ")
    assert get(bridge).reason == "too_large"


def test_headers_over_about_16_kib_are_refused(bridge):
    def fat(h):
        h.send_response(200)
        for index in range(30):
            h.send_header("X-Pad-%d" % index, "p" * 800)
        h.send_header("Content-Length", "2")
        h.end_headers()
        h.wfile.write(b"{}")

    bridge.respond = fat
    assert get(bridge).reason == "too_large"
    bridge.respond = reply(200, json.dumps(doc()).encode(), {"X-Pad": "p" * 4000})
    assert get(bridge).kind == OK                                       # a big but sane header block is fine


@pytest.mark.parametrize("body", [
    b"<html><body>Please sign in</body></html>", b"", b"null", b"[]", b"5", b'"text"', b"{}", b'{"v":1}', b"\xff\xfe\x00",
    b'{"v":"1","sources":{},"counts":{},"agents":[]}', b'{"v":0,"sources":{},"counts":{},"agents":[]}',
    b'{"v":1,"sources":{},"counts":{"working":1},"agents":[]}', b'{"v":1,"sources":[],"counts":{},"agents":[]}',
    b"[" * 60000, b'{"v":1,"agents":' + b"[" * 100 + b"]" * 99,
])
def test_a_body_that_is_not_a_status_document_is_a_bad_response(bridge, body):
    bridge.respond = ok(body)
    result = get(bridge)
    assert (result.kind, result.reason, result.http_status) == (ERROR, "bad_response", 200)


@pytest.mark.parametrize("version", [2, 3, 17])
def test_a_newer_major_version_is_unsupported_not_malformed(bridge, version):
    bridge.respond = ok(json.dumps(doc(v=version)).encode())
    result = get(bridge)
    assert (result.kind, result.reason, result.http_status) == (ERROR, "unsupported_version", 200)


def test_a_newer_major_version_of_any_shape_is_unsupported(bridge):
    bridge.respond = ok(b'{"v":2}')
    assert get(bridge).reason == "unsupported_version"


def test_a_server_that_closes_without_an_answer_is_a_bad_response(bridge):
    def hang_up(h):
        h.close_connection = True

    bridge.respond = hang_up
    assert get(bridge).reason == "bad_response"


def test_garbage_instead_of_a_status_line_is_a_bad_response(bridge):
    def garbage(h):
        h.wfile.write(b"\x16\x03\x01 this is not http\r\n\r\n")
        h.close_connection = True

    bridge.respond = garbage
    assert get(bridge).reason == "bad_response"


# --- time: the deadline, slow servers, abort ---------------------------------------------------------------------------

def test_a_server_that_never_answers_times_out_at_the_deadline(bridge):
    bridge.respond = lambda h: bridge.release.wait(5)
    started = time.monotonic()
    result = get(bridge, deadline=QUICK)
    elapsed = time.monotonic() - started
    assert (result.kind, result.reason, result.http_status) == (ERROR, "timeout", None)
    assert QUICK - 0.1 <= elapsed < QUICK + 0.7


def test_a_slow_drip_body_cannot_hold_the_fetch_past_its_deadline(bridge):
    """One byte every 0.2 s never trips a per-read timeout; only the total deadline stops it."""
    payload = json.dumps(doc()).encode()

    def drip(h):
        h.send_response(200)
        h.send_header("Content-Length", str(len(payload)))
        h.end_headers()
        for index in range(len(payload)):
            h.wfile.write(payload[index:index + 1])
            time.sleep(0.2)

    bridge.respond = drip
    started = time.monotonic()
    result = get(bridge, deadline=QUICK)
    elapsed = time.monotonic() - started
    assert result.reason == "timeout" and elapsed < QUICK + 0.7
    assert len(payload) * 0.2 > 10                                       # the whole drip would have taken far longer


def test_slow_drip_headers_cannot_hold_the_fetch_either(bridge):
    def drip(h):
        for byte in b"HTTP/1.1 200 OK\r\nX-Slow: " + b"a" * 200:
            h.wfile.write(bytes([byte]))
            time.sleep(0.2)

    bridge.respond = drip
    started = time.monotonic()
    result = get(bridge, deadline=QUICK)
    assert result.reason == "timeout" and time.monotonic() - started < QUICK + 0.7


def test_the_default_deadline_is_three_seconds():
    assert bridge_fetch.TOTAL_DEADLINE == 3.0 and bridge_fetch.READ_SLICE <= 0.25


def test_an_abort_before_the_start_sends_nothing(bridge):
    result = get(bridge, should_abort=lambda: True)
    assert (result.kind, result.reason) == (ERROR, "aborted") and bridge.requests == []


def test_an_abort_while_waiting_for_the_answer_ends_the_fetch_quickly(bridge):
    bridge.respond = lambda h: bridge.release.wait(5)
    flag = threading.Event()
    timer = threading.Timer(0.3, flag.set)
    timer.start()
    started = time.monotonic()
    try:
        result = get(bridge, should_abort=flag.is_set)
    finally:
        timer.cancel()
    assert result.reason == "aborted" and time.monotonic() - started < 1.5       # far below the 3 s deadline


def test_an_abort_while_a_body_drips_in_ends_the_fetch_quickly(bridge):
    def drip(h):
        h.send_response(200)
        h.send_header("Content-Length", "1000")
        h.end_headers()
        for _ in range(1000):
            h.wfile.write(b" ")
            time.sleep(0.05)

    bridge.respond = drip
    calls = []
    started = time.monotonic()
    result = get(bridge, should_abort=lambda: calls.append(1) or time.monotonic() - started > 0.4)
    assert result.reason == "aborted" and time.monotonic() - started < 1.5 and len(calls) > 3


def test_an_abort_function_that_raises_does_not_stop_the_fetch(bridge):
    def broken():
        raise RuntimeError("flag broke")

    assert get(bridge, should_abort=broken).kind == OK


def test_the_clock_is_injectable_and_a_deadline_that_has_already_passed_times_out(bridge):
    ticks = iter([0.0, 0.0] + [10.0] * 50)                               # start, end of the budget, then time has passed
    result = get(bridge, clock=lambda: next(ticks), deadline=1.0)
    assert result.reason == "timeout"


# --- connection failures ---------------------------------------------------------------------------------------------------

def test_a_refused_connection_is_unreachable():
    result = fetch("http://127.0.0.1:%d" % free_port(), TOKEN)
    assert (result.kind, result.reason, result.http_status) == (ERROR, "unreachable", None)


def test_a_name_that_does_not_resolve_is_unreachable(monkeypatch):
    def no_such_name(*args, **kwargs):
        raise socket.gaierror(-2, "Name or service not known")

    monkeypatch.setattr(socket, "getaddrinfo", no_such_name)
    assert fetch("http://agents.invalid:8787", TOKEN).reason == "unreachable"


def test_https_to_a_plain_port_is_a_tls_error_and_the_token_is_never_sent(bridge):
    result = fetch(bridge.url.replace("http://", "https://"), TOKEN, deadline=2.0)
    assert (result.kind, result.reason) == (ERROR, "tls_error") and bridge.requests == []


def test_proxy_variables_are_ignored(bridge, monkeypatch):
    dead = "http://127.0.0.1:%d" % free_port()
    for name in ("HTTP_PROXY", "http_proxy", "HTTPS_PROXY", "https_proxy", "ALL_PROXY", "all_proxy"):
        monkeypatch.setenv(name, dead)
    monkeypatch.delenv("NO_PROXY", raising=False)
    monkeypatch.delenv("no_proxy", raising=False)
    result = get(bridge)
    assert result.kind == OK and len(bridge.requests) == 1


# --- configuration is checked before anything is sent -------------------------------------------------------------------

@pytest.mark.parametrize("url", ["", "   ", "ftp://127.0.0.1:1", "http://user:pw@127.0.0.1:1", "http://127.0.0.1:1/v1/status",
                                 "http://127.0.0.1:1?x=1", "127.0.0.1:1", "http://", None, 5])
def test_a_bad_url_is_invalid_config_and_nothing_is_sent(url):
    result = fetch(url, TOKEN)
    assert (result.kind, result.reason, result.http_status) == (ERROR, "invalid_config", None)


@pytest.mark.parametrize("token", ["", "   ", "a b", "tok\r\nX-Evil: 1", "tok\n", " " + TOKEN, TOKEN + " ", "café", "x" * 513,
                                   None, 5])
def test_a_bad_token_is_invalid_config_and_nothing_is_sent(bridge, token):
    result = fetch(bridge.url, token)
    assert (result.kind, result.reason, result.http_status) == (ERROR, "invalid_config", None) and bridge.requests == []


# --- secrecy -------------------------------------------------------------------------------------------------------------------

def test_no_failure_leaves_the_token_in_a_result_a_message_or_the_log(bridge, other, lines, monkeypatch):
    results = []
    for status in (401, 403, 421, 429, 500, 404):
        bridge.respond = reply(status, b"echo " + TOKEN.encode(), {"Retry-After": "3", "X-Echo": TOKEN})
        results.append(get(bridge))
    bridge.respond = reply(302, headers={"Location": other.url + "/?t=" + TOKEN}, length=False)
    results.append(get(bridge))
    bridge.respond = ok(b"echo " + TOKEN.encode())
    results.append(get(bridge))
    bridge.respond = ok(json.dumps(doc(v=2, token=TOKEN)).encode())
    results.append(get(bridge))
    bridge.respond = lambda h: bridge.release.wait(5)
    results.append(get(bridge, deadline=0.3))
    results.append(get(bridge, should_abort=lambda: True))
    results.append(fetch("http://127.0.0.1:%d" % free_port(), TOKEN))
    results.append(fetch(bridge.url.replace("http://", "https://"), TOKEN, deadline=1.0))
    results.append(fetch(bridge.url, TOKEN + "\r\nX-Evil: 1"))
    assert len(results) == 14 and all(r.kind == ERROR for r in results)
    for result in results:
        assert TOKEN not in repr(result)
        for name in result.__slots__:
            assert TOKEN not in str(getattr(result, name))
        assert result.reason in bridge_model.REASONS
        assert TOKEN not in (bridge_model.explain(result.reason, bridge.url) or "")
    assert not any(TOKEN in line for line in lines)


def test_a_result_never_carries_the_body_the_bridge_sent(bridge):
    body = doc()
    body["agents"][0]["alias"] = "SECRET-ALIAS-TEXT"
    body["note"] = "SECRET-BODY-TEXT"
    bridge.respond = ok(json.dumps(body).encode())
    result = get(bridge)
    assert "SECRET-BODY-TEXT" not in repr(result) and "SECRET-ALIAS-TEXT" not in repr(result)
    assert not hasattr(result, "body") and not hasattr(result, "__dict__")


def test_a_fetch_function_never_raises_whatever_goes_wrong(bridge, monkeypatch):
    def explode(*args, **kwargs):
        raise RuntimeError("boom " + TOKEN)

    monkeypatch.setattr(bridge_fetch, "_exchange", explode)
    result = get(bridge)
    assert result.kind == ERROR and result.reason == "bad_response" and TOKEN not in repr(result)


# --- masking --------------------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("url,masked", [
    ("http://192.168.1.20:8787", "http://192.168.1.20:8787"),
    ("https://Agents.LAN", "https://agents.lan"),
    ("http://user:hunter2@192.168.1.20:8787/v1/status?token=abc#frag", "http://192.168.1.20:8787"),
    ("http://[::1]:8787/x", "http://[::1]:8787"),
    ("http://h:badport", "<invalid url>"),
])
def test_mask_url_keeps_scheme_host_and_port_only(url, masked):
    assert mask_url(url) == masked


def test_mask_url_never_raises_on_odd_input():
    for value in (None, 5, b"x", "", "::::", "http://[", object()):
        assert isinstance(mask_url(value), str)

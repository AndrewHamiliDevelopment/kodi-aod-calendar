"""ical_fetch against a real HTTP server on loopback: limits, redirects, conditional requests, and no URL in any error."""
from __future__ import annotations

import http.client
import socket
import ssl
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from resources.lib import ical_fetch
from resources.lib.ical_fetch import ERROR, NOT_MODIFIED, OK, fetch, mask_url

ICS = "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nEND:VCALENDAR\r\n"
SECRET = "S3CRET-TOKEN-9f2a"


def direct_opener():
    """No proxy from the environment, redirects left to `fetch`."""
    return urllib.request.build_opener(urllib.request.ProxyHandler({}), ical_fetch._NoRedirect)


class Server:
    """A loopback HTTP server whose paths are answered by functions `fn(handler)` registered in `routes`."""

    def __init__(self):
        self.routes = {}
        self.requests = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def do_GET(self):
                outer.requests.append((self.path, {k.lower(): v for k, v in self.headers.items()}))
                route = outer.routes.get(self.path.split("?")[0])
                if route is None:
                    self.send_response(404)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                else:
                    route(self)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.httpd.daemon_threads = True
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.base = "http://127.0.0.1:%d" % self.httpd.server_address[1]

    def url(self, path):
        return self.base + path

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


def reply(body=ICS, status=200, headers=None, content_length=True):
    data = body.encode("utf-8") if isinstance(body, str) else body

    def route(h):
        h.send_response(status)
        for key, value in (headers or {}).items():
            h.send_header(key, value)
        if content_length:
            h.send_header("Content-Length", str(len(data)))
        else:
            h.send_header("Connection", "close")
            h.close_connection = True
        h.end_headers()
        h.wfile.write(data)
    return route


def redirect(location, status=302):
    return reply(b"", status, {"Location": location})


@pytest.fixture
def server():
    srv = Server()
    yield srv
    srv.close()


def get(url, **kw):
    kw.setdefault("opener", direct_opener())
    return fetch(url, **kw)


# --- success -----------------------------------------------------------------------------------------------

def test_a_feed_is_downloaded_with_its_validators_and_a_user_agent(server):
    server.routes["/feed.ics"] = reply(headers={"ETag": '"abc"', "Last-Modified": "Wed, 25 Nov 2026 10:00:00 GMT"})
    result = get(server.url("/feed.ics?token=" + SECRET))
    assert (result.status, result.text, result.etag, result.last_modified) == (
        OK, ICS, '"abc"', "Wed, 25 Nov 2026 10:00:00 GMT")
    path, headers = server.requests[0]
    assert headers["user-agent"] == ical_fetch.USER_AGENT and "service.alarmclock" in headers["user-agent"]
    assert "text/calendar" in headers["accept"] and "if-none-match" not in headers


def test_a_utf8_bom_is_removed_and_bad_bytes_are_replaced(server):
    server.routes["/bom"] = reply(b"\xef\xbb\xbf" + ICS.encode() + b"SUMMARY:caf\xc3\xa9 \xff\r\n")
    text = get(server.url("/bom")).text
    assert text.startswith("BEGIN:VCALENDAR") and "café" in text and "�" in text


def test_a_body_without_content_length_is_read_to_the_end(server):
    server.routes["/stream"] = reply(content_length=False)
    assert get(server.url("/stream")).text == ICS


def test_a_page_that_is_not_a_calendar_is_refused(server):
    server.routes["/login"] = reply("<html><body>Please sign in</body></html>")
    result = get(server.url("/login"))
    assert (result.status, result.error) == (ERROR, "not an iCalendar feed")


# --- conditional requests --------------------------------------------------------------------------------------

def test_validators_are_sent_and_a_304_keeps_the_data(server):
    server.routes["/c"] = lambda h: reply(status=304, body=b"")(h) if h.headers.get("If-None-Match") else reply()(h)
    result = get(server.url("/c"), etag='"abc"', last_modified="Wed, 25 Nov 2026 10:00:00 GMT")
    assert result.status == NOT_MODIFIED and result.etag == '"abc"'
    headers = server.requests[0][1]
    assert headers["if-none-match"] == '"abc"' and headers["if-modified-since"] == "Wed, 25 Nov 2026 10:00:00 GMT"


def test_a_304_nobody_asked_for_is_an_error(server):
    server.routes["/c"] = reply(b"", status=304)
    assert get(server.url("/c")).error == "HTTP 304"


# --- HTTP errors and network errors ------------------------------------------------------------------------------

@pytest.mark.parametrize("status", [401, 403, 404, 410, 500, 503])
def test_http_errors_report_the_status_only(server, status):
    server.routes["/e/%s" % SECRET] = reply(b"", status)
    result = get(server.url("/e/%s" % SECRET))
    assert (result.status, result.error) == (ERROR, "HTTP %d" % status)
    assert SECRET not in repr(result)


def test_a_204_is_not_a_feed(server):
    server.routes["/n"] = reply(b"", 204)
    assert get(server.url("/n")).error == "HTTP 204"


def test_connection_refused():
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    result = get("http://127.0.0.1:%d/%s.ics" % (port, SECRET))
    assert result.status == ERROR and result.error in ("connection refused", "connection failed")
    assert SECRET not in result.error


def test_dns_failure_is_a_fixed_phrase(monkeypatch):
    def fail(*args, **kwargs):
        raise socket.gaierror(-2, "Name or service not known: " + SECRET)

    monkeypatch.setattr(socket, "getaddrinfo", fail)
    result = get("http://%s.example/feed.ics" % SECRET)
    assert result.error == "DNS lookup failed"


@pytest.mark.parametrize("url", ["", "   ", "not a url", "http://", "http://[::1", "ftp://host/x", "file:///etc/passwd",
                                 "javascript:alert(1)", "//host/x", None, 5, b"http://x"])
def test_unusable_urls_give_errors_not_exceptions(url):
    result = fetch(url, opener=direct_opener())
    assert result.status == ERROR and result.error


def test_only_http_and_https_are_fetched():
    assert fetch("ftp://host/feed.ics", opener=direct_opener()).error == "unsupported URL scheme"
    assert fetch("file:///etc/passwd", opener=direct_opener()).error == "unsupported URL scheme"
    assert fetch("webcal://host/feed.ics", opener=direct_opener()).error == "unsupported URL scheme"


def test_describe_never_returns_exception_text():
    cases = [
        (urllib.error.URLError(socket.timeout("timed out " + SECRET)), "timed out"),
        (urllib.error.URLError(ssl.SSLError(1, SECRET)), "TLS error"),
        (urllib.error.URLError(ConnectionResetError(SECRET)), "connection lost"),
        (urllib.error.URLError("https://host/" + SECRET), "connection failed"),
        (socket.timeout(SECRET), "timed out"),
        (http.client.InvalidURL(SECRET), "invalid URL"),
        (http.client.BadStatusLine(SECRET), "invalid response"),
        (ValueError(SECRET), "invalid URL"),
        (OSError(SECRET), "network error"),
        (RuntimeError(SECRET), "fetch failed"),
    ]
    for exc, phrase in cases:
        assert ical_fetch._describe(exc) == phrase, exc


# --- redirects ---------------------------------------------------------------------------------------------------------

def test_up_to_three_redirects_are_followed_including_relative_ones(server):
    server.routes["/r0"] = redirect("/r1", 301)
    server.routes["/r1"] = redirect(server.url("/r2"), 302)
    server.routes["/r2"] = redirect("r3", 307)
    server.routes["/r3"] = reply()
    result = get(server.url("/r0"))
    assert result.status == OK and [p for p, _ in server.requests] == ["/r0", "/r1", "/r2", "/r3"]


def test_a_fourth_redirect_is_one_too_many(server):
    for i in range(5):
        server.routes["/r%d" % i] = redirect("/r%d" % (i + 1))
    server.routes["/r5"] = reply()
    assert get(server.url("/r0")).error == "too many redirects"
    assert len(server.requests) == 4


def test_a_redirect_loop_ends(server):
    server.routes["/a"] = redirect("/b")
    server.routes["/b"] = redirect("/a")
    assert get(server.url("/a")).error == "too many redirects"


@pytest.mark.parametrize("target", ["ftp://127.0.0.1/feed.ics", "file:///etc/passwd", "gopher://x/", "webcal://x/feed.ics"])
def test_a_redirect_to_another_scheme_is_refused(server, target):
    server.routes["/r"] = redirect(target)
    assert get(server.url("/r")).error == "unsupported URL scheme"


def test_a_redirect_without_a_location_is_an_error(server):
    server.routes["/r"] = reply(b"", 302)
    assert get(server.url("/r")).error == "redirect without a location"


def test_the_validators_are_sent_again_on_the_redirect_target(server):
    server.routes["/r"] = redirect("/final")
    server.routes["/final"] = reply(b"", 304)
    result = get(server.url("/r"), etag='"x"')
    assert result.status == NOT_MODIFIED and server.requests[1][1]["if-none-match"] == '"x"'


# --- limits ----------------------------------------------------------------------------------------------------------------

def test_default_limits_are_the_documented_ones():
    assert ical_fetch.MAX_BYTES == 5 * 1024 * 1024 and ical_fetch.MAX_REDIRECTS == 3
    assert ical_fetch.CONNECT_TIMEOUT == 10.0 and ical_fetch.TOTAL_TIMEOUT == 30.0


def test_a_body_over_the_limit_is_refused_with_and_without_a_declared_length(server, monkeypatch):
    monkeypatch.setattr(ical_fetch, "MAX_BYTES", 2000)
    big = ICS + "X-PAD:" + "a" * 3000 + "\r\n"
    server.routes["/declared"] = reply(big)
    server.routes["/undeclared"] = reply(big, content_length=False)
    server.routes["/exact"] = reply(ICS + "X-PAD:" + "a" * (2000 - len(ICS) - 8) + "\r\n")
    assert get(server.url("/declared")).error == "feed too large"
    assert get(server.url("/undeclared")).error == "feed too large"
    assert get(server.url("/exact")).status == OK


def test_a_connection_that_never_answers_times_out(server, monkeypatch):
    monkeypatch.setattr(ical_fetch, "CONNECT_TIMEOUT", 0.3)

    def silent(h):
        time.sleep(1.5)

    server.routes["/slow"] = silent
    start = time.monotonic()
    result = get(server.url("/slow"))
    assert result.error == "timed out" and time.monotonic() - start < 1.4


def test_a_body_that_trickles_in_hits_the_total_timeout(server, monkeypatch):
    monkeypatch.setattr(ical_fetch, "TOTAL_TIMEOUT", 0.6)
    monkeypatch.setattr(ical_fetch, "CHUNK", 16)

    def drip(h):
        h.send_response(200)
        h.send_header("Content-Length", "400")
        h.end_headers()
        try:
            for _ in range(40):
                h.wfile.write(b"x" * 10)
                h.wfile.flush()
                time.sleep(0.15)
        except OSError:
            pass

    server.routes["/drip"] = drip
    start = time.monotonic()
    result = get(server.url("/drip"))
    assert result.error == "timed out" and time.monotonic() - start < 2.5


def test_the_total_timeout_covers_the_redirects_too(server, monkeypatch):
    now = [100.0]

    def clock():
        now[0] += 12.0                      # every look at the clock "costs" 12 s
        return now[0]

    server.routes["/r"] = redirect("/final")
    server.routes["/final"] = reply()
    assert get(server.url("/r"), clock=clock).error == "timed out"


def test_abort_is_honoured_before_the_request_and_between_chunks(server):
    server.routes["/f"] = reply()
    assert get(server.url("/f"), should_abort=lambda: True).error == "aborted"
    assert server.requests == []
    calls = []

    def abort_later():
        calls.append(1)
        return len(calls) > 2

    assert get(server.url("/f"), should_abort=abort_later).error == "aborted"


# --- masking -----------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("url,expected", [
    ("https://calendar.google.com/calendar/ical/a%40b/private-" + SECRET + "/basic.ics", "https://calendar.google.com"),
    ("http://user:%s@192.168.1.20:5232/dav/cal.ics?x=%s" % (SECRET, SECRET), "http://192.168.1.20"),
    ("HTTPS://Example.COM:8443/a", "https://example.com"),
    ("http://[fe80::1]:80/x", "http://[fe80::1]"),
    ("webcal://host/x", "webcal://host"),
    ("", "?://?"),
    ("not a url", "?://?"),
])
def test_mask_url_keeps_only_scheme_and_host(url, expected):
    masked = mask_url(url)
    assert masked == expected and SECRET not in masked


@pytest.mark.parametrize("value", [None, 5, b"x", object(), "http://[::1"])
def test_mask_url_never_raises(value):
    assert isinstance(mask_url(value), str)


def test_no_failure_phrase_contains_the_url(server):
    server.routes["/t/%s" % SECRET] = reply(b"", 500)
    results = [get(server.url("/t/%s?k=%s" % (SECRET, SECRET))),
               get(server.url("/missing/%s" % SECRET)),
               get("ftp://h/%s" % SECRET),
               get("http://127.0.0.1:1/%s" % SECRET)]
    for result in results:
        assert result.status == ERROR and SECRET not in (result.error or "") and SECRET not in repr(result)

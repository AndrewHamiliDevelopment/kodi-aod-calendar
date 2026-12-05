"""Stdlib-only HTTP server core: auth, LAN check, limits, static files, range-capable file responses.

The REST routes (Tasks 19-21) are registered on a `Router` and handed to `ApiServer`; this module knows nothing
about alarms, Kodi or the player. It must not import `xbmc*` (logging goes through `resources.lib.log`).

Request pipeline, in order, for every request:
 1. LAN check on `client_address[0]` only (never a header): non-LAN -> 403 `forbidden`, connection closed.
 1b. Host check (DNS-rebinding defence), for every path including static files and before auth or routing: the `Host`
    header (port stripped, case-insensitive) must be an IPv4/IPv6 literal, `localhost`, this machine's own host name
    (`socket.gethostname()`, with and without `.local`) or one of the extra names the `allowed_hosts` callable returns
    (the add-on setting `web_ui_allowed_hosts`, comma separated, read fresh, cached for 5 s). Another well-formed name
    -> 421 `bad_host` (connection closed); a malformed, repeated or (HTTP/1.1) missing Host -> 400 `bad_request`; a
    missing Host is accepted only for an HTTP/1.0 request. This stops a web page on another site, whose DNS name was
    re-pointed at this box, from talking to the API with the browser's own (cookie) credentials.
 2. Route lookup: `/builtin/...` (read-only PNGs from `builtin_root`), then the router, then, for paths outside
    `/api/`, static files from `web_root`. Unknown path -> 404, wrong method -> 405 with `Allow`.
 3. Auth (routes registered with `auth=True`): `Authorization: Bearer <password>` or a valid `alarmclock_session` cookie.
 4. CSRF: for POST/PUT/PATCH/DELETE with an `Origin` header that is not Bearer-authenticated, the Origin host must
    equal the `Host` header, else 403 `bad_origin`. No CORS headers are ever sent.
 5. Body limits, before any body byte is read: `Transfer-Encoding` (chunked) -> 411; missing Content-Length on
    POST/PUT/PATCH -> 411; bad Content-Length -> 400; larger than the route's `max_body` -> 413 + connection close.
    The body read has a deadline per route (see `ApiServer.body_deadline_for`): small JSON bodies get about 10 s, only
    routes with a large `max_body` (uploads) get up to `body_deadline`. A route that reads JSON (`Request.json`) requires
    `Content-Type: application/json`, else 415 `unsupported_media_type`.
 6. The handler runs; `HttpError` becomes a JSON error, anything else a generic 500 (traceback only in the log).

Chunked request bodies are refused with 411 (not 501): the request is well formed HTTP/1.1, the client just has to
send a Content-Length, which every uploader we serve (fetch with a Blob/File, curl --data-binary) does.

Error bodies are always `{"error": {"code": ..., "message": ...}}`. Codes: `unauthorized` (401), `forbidden` (403,
non-LAN), `bad_origin` (403), `bad_host` (421), `rate_limited` (429, with `Retry-After`), `not_found` (404), `method_not_allowed` (405,
with `Allow`), `payload_too_large` (413), `length_required` (411), `bad_request` (400: malformed request, bad
Content-Length, bad query), `bad_json` (400), `unsupported_media_type` (415), `range_not_satisfiable` (416), `uri_too_long` (414),
`headers_too_large` (431), `not_implemented` (501), `internal` (500); handlers may raise any other code (the upload routes
use `storage_full` (507), see api_uploads.py).

Route existence is public: an unknown `/api/x` is 404 and a known route is 401 (no credentials) or 405 (wrong method)
even when unauthenticated. `ApiServer.router` is a snapshot of the caller's `Router` taken at construction time.

Resource limits: at most `max_connections` live connections and at most `max_connections_per_ip` of them per client
IP (IPv6 clients are counted per /64); an extra socket gets a best-effort, non-blocking `503` with `Retry-After: 2` and
`Connection: close` and is closed at once. A connection that sends no first byte of a request line within
`first_byte_timeout` (a new connection or an idle keep-alive one) is closed; besides that a per-receive idle timeout,
an absolute `header_deadline` for the request line plus headers (counted from the first byte) and an absolute
`body_deadline` for reading a body apply; non-LAN peers are dropped at accept time without a thread.

Login sessions live in memory only (random, at most 32, 12 h of age), the password is compared with
`hmac.compare_digest`, and failed logins and failed Bearer attempts share one per-IP limiter (5 per 60 s, then 429)
and a global budget across all addresses (30 failures per 60 s, then 429 for every password attempt, a valid session
cookie keeps working). The session cookie is named `alarmclock_session`; a Bearer token is compared as the raw header
bytes and, for a client that sent Latin-1, as its UTF-8 encoding, so non-ASCII passwords work as Bearer tokens too.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import socket
import socketserver
import stat
import sys
import threading
import time
import traceback
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Dict, FrozenSet, Iterable, List, Optional, Set, Tuple
from urllib.parse import parse_qsl, urlsplit

from resources.lib import log
from resources.lib.httpcore import (  # noqa: F401  (re-exported: `from resources.lib.server import ...`)
    MAX_EXTRA_HOSTS, UNSATISFIABLE, BodyReader, Handler, HeaderReader, Headers, HttpError, RateLimiter, Request, Response, Route, Router,
    SessionStore, cookie_value, cookie_values, host_allowed, is_lan_ip, mime_for, normalise_host_names, own_host_names,
    parse_host, parse_host_list, parse_range, rate_key, resolve_static)

CHUNK_BYTES = 64 * 1024
DEFAULT_TIMEOUT = 30.0  # per receive; also the limit for an idle keep-alive connection
DEFAULT_HEADER_DEADLINE = 10.0  # request line + all headers, in total, from the first byte
DEFAULT_BODY_DEADLINE = 60.0  # reading a request body, in total: the ceiling (uploads on slow Wi-Fi: raise it)
BODY_DEADLINE_BASE = 10.0  # a route's body deadline is min(ceiling, BASE + max_body / RATE): small bodies get ~10 s
BODY_DEADLINE_RATE = 50_000.0  # bytes per second a client must at least keep up for a route that takes big bodies
DEFAULT_FIRST_BYTE_TIMEOUT = 10.0  # no first byte of a request line (new or idle keep-alive connection): closed
DEFAULT_MAX_CONNECTIONS = 32
DEFAULT_MAX_CONNECTIONS_PER_IP = 16
HOST_CACHE_SECONDS = 5.0  # how long the extra allowed host names are reused before the setting is read again
SESSION_TTL = 12 * 3600
MAX_SESSIONS = 32
LOGIN_MAX_BODY = 4096
GLOBAL_LOGIN_LIMIT = 30  # failed password attempts per minute across all addresses (the per-IP limit is 5)
GLOBAL_KEY = "*"
SESSION_COOKIE = "alarmclock_session"
ASCII_BLANKS = " \t"  # what is stripped around a Bearer token: never Unicode blanks, a UTF-8 byte may decode to one
STATE_CHANGING = ("POST", "PUT", "PATCH", "DELETE")
BODY_REQUIRED = ("POST", "PUT", "PATCH")
HTML_CSP = ("default-src 'self'; img-src 'self' data: blob:; media-src 'self' blob:; style-src 'self'; "
            "script-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'; object-src 'none'")
_STATUS_CODES = {
    400: "bad_request", 403: "forbidden", 404: "not_found", 405: "method_not_allowed", 408: "request_timeout",
    411: "length_required", 413: "payload_too_large", 414: "uri_too_long", 416: "range_not_satisfiable",
    421: "bad_host", 429: "rate_limited", 431: "headers_too_large", 500: "internal", 501: "not_implemented", 503: "service_unavailable",
    505: "bad_request",
}
_DISCONNECTS = (ConnectionError, socket.timeout)
_BUSY_BODY = b'{"error":{"code":"service_unavailable","message":"Too many connections; retry shortly"}}'
BUSY_RESPONSE = (b"HTTP/1.1 503 Service Unavailable\r\nRetry-After: 2\r\nConnection: close\r\n"
                 b"Content-Type: application/json; charset=utf-8\r\nCache-Control: no-store\r\n"
                 b"X-Content-Type-Options: nosniff\r\nContent-Length: " + str(len(_BUSY_BODY)).encode() + b"\r\n\r\n" + _BUSY_BODY)


def _sanitize(value: Any) -> str:
    return str(value).replace("\r", " ").replace("\n", " ").replace("\x00", " ")


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    _expect_100 = False
    _body: Optional[BodyReader] = None
    _head_sent = False

    # -- plumbing ---------------------------------------------------------------------------------------------

    def version_string(self) -> str:
        return "alarmclock"

    def setup(self) -> None:
        self.timeout = self.server.api.timeout  # type: ignore[attr-defined]
        super().setup()
        api = self.server.api  # type: ignore[attr-defined]
        self._real_rfile = self.rfile
        self.rfile = HeaderReader(self.rfile, self.connection, api.timeout, api.header_deadline,  # type: ignore[assignment]
                                  api.first_byte_timeout)
        self.server.track(self.connection)  # type: ignore[attr-defined]

    def finish(self) -> None:
        try:
            super().finish()
        finally:
            self.server.untrack(self.connection)  # type: ignore[attr-defined]

    def handle_one_request(self) -> None:
        self.rfile.begin_request()  # type: ignore[attr-defined]
        super().handle_one_request()

    def log_message(self, format: str, *args: Any) -> None:  # never echo request lines (they carry query strings)
        try:
            log.debug("http %s: %s", self.client_address[0], format % args)
        except Exception:  # noqa: BLE001
            pass

    def log_request(self, code: Any = "-", size: Any = "-") -> None:
        pass

    def handle_expect_100(self) -> bool:
        # `100 Continue` is sent only after the route, auth and size checks pass (see `_dispatch`).
        self._expect_100 = True
        return True

    def send_error(self, code: int, message: Optional[str] = None, explain: Optional[str] = None) -> None:
        try:
            phrase = HTTPStatus(code).phrase
        except ValueError:
            phrase = "Error"
        self.close_connection = True
        self._respond_error(HttpError(code, _STATUS_CODES.get(code, "error"), phrase, {"Connection": "close"}))

    def do_GET(self) -> None:
        self._dispatch()

    do_HEAD = do_POST = do_PUT = do_PATCH = do_DELETE = do_OPTIONS = do_GET

    # -- request handling -------------------------------------------------------------------------------------

    def _dispatch(self) -> None:
        self._body = None
        self._head_sent = False
        self.rfile.end_headers()  # type: ignore[attr-defined]  # the header deadline ends here; the body has its own
        try:
            try:
                response = self._materialize(self._route())
            except HttpError as exc:
                response = self._error_response(exc)
            except _DISCONNECTS:
                self.close_connection = True
                return
            except Exception:  # noqa: BLE001
                log.error("http: handler failed for %s %r\n%s", self.command, self.path.split("?", 1)[0], traceback.format_exc())
                response = self._error_response(HttpError(500, "internal", "Internal server error"))
            try:
                self._send(response)
            except _DISCONNECTS:
                self.close_connection = True
            except Exception:  # noqa: BLE001
                # Never a second response once the status line may be out; before that, a generic 500.
                log.error("http: sending the response for %s %r failed\n%s", self.command, self.path.split("?", 1)[0], traceback.format_exc())
                self.close_connection = True
                if not self._head_sent:
                    try:
                        self._send(self._error_response(HttpError(500, "internal", "Internal server error")), force_close=True)
                    except Exception:  # noqa: BLE001
                        pass
        finally:
            self._expect_100 = False
            try:
                self.connection.settimeout(self.timeout)  # undo any per-read deadline shrinking
            except OSError:
                pass

    def _materialize(self, response: Response) -> Response:
        """Turn the handler's body into bytes now, inside the guarded block, so a bad body becomes a clean 500."""
        if not isinstance(response.status, int) or isinstance(response.status, bool) or not 200 <= response.status <= 599:
            raise TypeError("invalid response status %r" % (response.status,))
        if response.file_path is not None:
            return response
        body, content_type = response.body, response.content_type
        if isinstance(body, (dict, list)):
            data = json.dumps(body, separators=(",", ":"), allow_nan=False).encode("utf-8")
            content_type = content_type or "application/json; charset=utf-8"
        elif body is None:
            data = b""
        elif isinstance(body, str):
            data = body.encode("utf-8")
            content_type = content_type or "text/plain; charset=utf-8"
        elif isinstance(body, (bytes, bytearray, memoryview)):
            data = bytes(body)
            content_type = content_type or "application/octet-stream"
        else:
            raise TypeError("unsupported response body type %r" % type(body))
        return Response(response.status, data, response.headers, None, content_type)

    def _route(self) -> Response:
        api: ApiServer = self.server.api  # type: ignore[attr-defined]
        ip = api.resolve_client_ip(self.client_address)
        if not is_lan_ip(ip):
            raise HttpError(403, "forbidden", "Only LAN clients are allowed", {"Connection": "close"})
        api.check_host(self.headers, self.request_version)
        method = self.command
        raw_path, _, rest = self.path.partition("?")
        raw_query = rest.partition("#")[0]
        raw_path = raw_path.partition("#")[0]
        if not raw_path.startswith("/"):
            raise HttpError(400, "bad_request", "Bad request target")
        lookup = "GET" if method == "HEAD" else method

        if raw_path == "/builtin" or raw_path.startswith("/builtin/"):
            if lookup != "GET":
                raise HttpError(405, "method_not_allowed", "Method not allowed", {"Allow": "GET, HEAD"})
            self._check_framing(lookup, 0)
            path = resolve_static(api.builtin_root, raw_path[len("/builtin/"):], index=None)
            if path is None or os.path.splitext(path)[1].lower() != ".png":
                raise HttpError(404, "not_found", "Not found")
            return Response(file_path=path, content_type="image/png", headers={"Cache-Control": "no-cache"})

        match = api.router.resolve(lookup, raw_path)
        if match.route is None:
            is_api = raw_path == "/api" or raw_path.startswith("/api/")
            if match.allowed:
                raise HttpError(405, "method_not_allowed", "Method not allowed", {"Allow": ", ".join(match.allowed)})
            if is_api:
                raise HttpError(404, "not_found", "Not found")
            if lookup != "GET":
                raise HttpError(405, "method_not_allowed", "Method not allowed", {"Allow": "GET, HEAD"})
            self._check_framing(lookup, 0)
            path = resolve_static(api.web_root, raw_path[1:])
            if path is None:
                raise HttpError(404, "not_found", "Not found")
            return Response(file_path=path, headers={"Cache-Control": "no-cache"})

        route = match.route
        how = api.authenticate(self.headers, ip) if route.auth else None
        if method in STATE_CHANGING and how != "bearer":
            api.check_origin(self.headers)
        length = self._check_framing(method, route.max_body)
        try:
            query = dict(reversed(parse_qsl(raw_query, keep_blank_values=True, max_num_fields=100)))
        except ValueError:
            raise HttpError(400, "bad_request", "Bad query string") from None
        self._body = BodyReader(self._real_rfile, length, self.connection,
                                time.monotonic() + api.body_deadline_for(route.max_body), api.timeout)
        request = Request(method, raw_path, query, Headers(self.headers.items()), length, self._body, match.params, ip, route.max_body)
        if self._expect_100 and length > 0:
            self.send_response_only(HTTPStatus.CONTINUE)
            self.end_headers()
        self._expect_100 = False
        result = route.handler(request)
        if not isinstance(result, Response):
            raise TypeError("handler for %s %s returned %r" % (route.method, route.pattern, type(result)))
        return result

    def _check_framing(self, method: str, max_body: int) -> int:
        """Validate Transfer-Encoding / Content-Length before the body is touched; return the body length."""
        headers = self.headers
        close = {"Connection": "close"}
        if headers.get("Transfer-Encoding") is not None:
            raise HttpError(411, "length_required", "Chunked request bodies are not supported; send Content-Length", close)
        values = headers.get_all("Content-Length") or []
        if len(values) > 1:
            raise HttpError(400, "bad_request", "Multiple Content-Length headers", close)
        if not values:
            if method in BODY_REQUIRED:
                raise HttpError(411, "length_required", "Content-Length is required", close)
            return 0
        text = values[0].strip()
        if not (text.isascii() and text.isdigit()) or len(text) > 15:
            raise HttpError(400, "bad_request", "Invalid Content-Length", close)
        length = int(text)
        if length > max_body:
            raise HttpError(413, "payload_too_large", "Request body is too large", close)
        return length

    # -- responses --------------------------------------------------------------------------------------------

    def _error_response(self, exc: HttpError) -> Response:
        body = {"error": {"code": exc.code, "message": exc.message}}
        return self._materialize(Response(exc.status, body, dict(exc.headers)))

    def _respond_error(self, exc: HttpError) -> None:
        try:
            self._send(self._error_response(exc), force_close=True)
        except Exception:  # noqa: BLE001
            self.close_connection = True

    def _body_unread(self) -> bool:
        if self._body is not None:
            return self._body.remaining > 0
        headers = getattr(self, "headers", None)
        if headers is None:
            return False
        if headers.get("Transfer-Encoding") is not None:
            return True
        return (headers.get("Content-Length") or "0").strip() not in ("", "0")

    def _begin(self, status: int, content_type: Optional[str], extra: Dict[str, str], length: Optional[int],
               default_cache: str, force_close: bool = False) -> None:
        headers: Dict[str, str] = {}
        if content_type:
            headers["Content-Type"] = content_type
        headers["Cache-Control"] = default_cache
        headers["X-Content-Type-Options"] = "nosniff"
        if content_type and content_type.lower().startswith("text/html"):
            headers["Content-Security-Policy"] = HTML_CSP
            headers["X-Frame-Options"] = "DENY"
            headers["Referrer-Policy"] = "no-referrer"
        for key, value in extra.items():
            if key.lower() in ("content-length", "transfer-encoding"):
                continue
            headers = {k: v for k, v in headers.items() if k.lower() != key.lower()}
            headers[key] = value
        if length is not None:
            headers["Content-Length"] = str(length)
        if force_close or self._body_unread():
            headers["Connection"] = "close"
        self._head_sent = True  # from here on a failure can only close the connection
        self.send_response(status)
        for key, value in headers.items():
            self.send_header(_sanitize(key), _sanitize(value))
        self.end_headers()

    def _send(self, response: Response, force_close: bool = False) -> None:
        head = self.command == "HEAD"
        status = response.status
        extra = dict(response.headers or {})
        if response.file_path is not None and status < 400:
            self._send_file(response, extra, head, force_close)
            return
        data = response.body if isinstance(response.body, bytes) else b""
        content_type = response.content_type
        no_body = status in (204, 304) or 100 <= status < 200
        if no_body:
            data, content_type = b"", None
        self._begin(status, content_type, extra, None if no_body else len(data), "no-store", force_close)
        if not head and data:
            self.wfile.write(data)

    def _send_file(self, response: Response, extra: Dict[str, str], head: bool, force_close: bool) -> None:
        try:
            handle = open(response.file_path, "rb")  # type: ignore[arg-type]
        except OSError:
            self._send(self._error_response(HttpError(404, "not_found", "Not found")), force_close)
            return
        with handle:
            size = os.fstat(handle.fileno())
            if not stat.S_ISREG(size.st_mode):
                self._send(self._error_response(HttpError(404, "not_found", "Not found")), force_close)
                return
            total = size.st_size
            start, length, status = 0, total, response.status
            range_header = self.headers.get("Range")
            if range_header and status == 200 and self.command in ("GET", "HEAD") and self.headers.get("If-Range") is None:
                parsed = parse_range(range_header, total)
                if parsed is UNSATISFIABLE:
                    exc = HttpError(416, "range_not_satisfiable", "Requested range not satisfiable", {"Content-Range": "bytes */%d" % total})
                    self._send(self._error_response(exc), force_close)
                    return
                if parsed is not None:
                    first, last = parsed
                    start, length, status = first, last - first + 1, 206
                    extra["Content-Range"] = "bytes %d-%d/%d" % (first, last, total)
            extra["Accept-Ranges"] = "bytes"
            content_type = response.content_type or mime_for(response.file_path or "")
            self._begin(status, content_type, extra, length, "no-store", force_close)
            if head or length == 0:
                return
            try:
                handle.seek(start)
                remaining = length
                while remaining > 0:
                    chunk = handle.read(min(CHUNK_BYTES, remaining))
                    if not chunk:  # the file shrank while streaming: the promised length cannot be met
                        self.close_connection = True
                        return
                    self.wfile.write(chunk)
                    remaining -= len(chunk)
            except OSError as exc:
                if not isinstance(exc, _DISCONNECTS):
                    log.warning("http: reading %r failed mid-stream: %s", os.path.basename(response.file_path or ""), exc)
                self.close_connection = True


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 32

    def __init__(self, address: Tuple[str, int], api: "ApiServer") -> None:
        self.api = api
        self._slots = threading.BoundedSemaphore(api.max_connections)
        self._active = 0                       # connections holding a slot (read-only view: active_connections)
        self._per_ip: Dict[str, int] = {}      # live connections per client key; an entry is dropped at zero
        self._keys: Dict[Any, str] = {}        # connection socket -> the key it was counted under
        self._conns: Set[socket.socket] = set()
        self._conns_lock = threading.Lock()
        if ":" in address[0]:
            self.address_family = socket.AF_INET6
        super().__init__(address, _Handler)

    def server_bind(self) -> None:
        if self.address_family == socket.AF_INET6 and hasattr(socket, "IPV6_V6ONLY"):
            try:
                self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)  # `::` also accepts IPv4 clients
            except OSError:
                pass
        # Skip HTTPServer.server_bind: it calls socket.getfqdn(host), a reverse-DNS lookup that can block for many
        # seconds on a box with broken DNS. server_name is only informational here.
        socketserver.TCPServer.server_bind(self)
        host, port = self.server_address[:2]
        self.server_name = host
        self.server_port = port

    def verify_request(self, request: Any, client_address: Any) -> bool:
        """Drop non-LAN peers at accept time: no thread, no answer. Uses the socket's own peer address, not the
        overridable `resolve_client_ip` seam (the handler still applies the seam and answers 403)."""
        if is_lan_ip(client_address[0]):
            return True
        log.debug("http: dropped connection from non-LAN address %s", client_address[0])
        return False

    def _ip_key(self, client_address: Any) -> str:
        try:
            ip = self.api.resolve_client_ip(client_address)
        except Exception:  # noqa: BLE001
            ip = str(client_address[0])
        return rate_key(str(ip))

    @staticmethod
    def _reject_busy(request: Any) -> None:
        """Best effort, never blocking and never raising: a tiny 503 on a fresh socket (its send buffer is empty, so the
        non-blocking send takes it whole) after draining what the client already sent, so closing does not reset the
        answer away."""
        try:
            request.setblocking(False)
            try:
                request.recv(4096)
            except OSError:
                pass
            request.send(BUSY_RESPONSE)
        except Exception:  # noqa: BLE001
            pass

    def _refuse(self, request: Any) -> None:
        self._reject_busy(request)
        self.shutdown_request(request)

    def process_request(self, request: Any, client_address: Any) -> None:
        """Cap the live connections, in total and per client IP: an extra socket is answered with a best-effort 503 and
        closed straight away, without a thread."""
        if not self._slots.acquire(blocking=False):
            log.debug("http: connection limit reached, dropping %s", client_address[0])
            self._refuse(request)
            return
        key = self._ip_key(client_address)
        with self._conns_lock:
            count = self._per_ip.get(key, 0)
            over = count >= self.api.max_connections_per_ip
            if not over:
                self._per_ip[key] = count + 1
                self._keys[request] = key
                self._active += 1
        if over:
            self._slots.release()
            log.debug("http: per-address connection limit reached, dropping %s", client_address[0])
            self._refuse(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self._release(request)  # the handler thread never started
            raise

    def _release(self, request: Any) -> None:
        """Give back the slot of `request`, once: a request that holds no slot (refused, or already released) is a no-op."""
        with self._conns_lock:
            if request not in self._keys:
                return
            key = self._keys.pop(request)
            left = self._per_ip.get(key, 0) - 1
            if left > 0:
                self._per_ip[key] = left
            else:
                self._per_ip.pop(key, None)
            self._slots.release()
            self._active -= 1      # after the slot release: 0 active means every slot is back

    def shutdown_request(self, request: Any) -> None:
        """Release the slot before the socket closes, so a client that sees EOF finds its slot already back."""
        try:
            self._release(request)
        finally:
            super().shutdown_request(request)

    def process_request_thread(self, request: Any, client_address: Any) -> None:
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._release(request)   # no-op when shutdown_request already did it

    @property
    def connections_by_ip(self) -> Dict[str, int]:
        """A copy of the live per-client counters (keys are `rate_key` values); empty once every connection is gone."""
        with self._conns_lock:
            return dict(self._per_ip)

    @property
    def active_connections(self) -> int:
        with self._conns_lock:
            return self._active

    def track(self, conn: socket.socket) -> None:
        with self._conns_lock:
            self._conns.add(conn)

    def untrack(self, conn: socket.socket) -> None:
        with self._conns_lock:
            self._conns.discard(conn)

    def close_connections(self) -> None:
        with self._conns_lock:
            conns = list(self._conns)
        for conn in conns:
            try:
                conn.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def handle_error(self, request: Any, client_address: Any) -> None:
        exc = sys.exc_info()[1]
        if isinstance(exc, _DISCONNECTS):
            log.debug("http: client %s went away: %s", client_address[0], exc)
            return
        log.error("http: unhandled error for %s\n%s", client_address[0], traceback.format_exc())


class ApiServer:
    def __init__(self, *, host: str, port: int, password: str, web_root: str, builtin_root: str, router: Router,
                 clock: Callable[[], float] = time.monotonic, timeout: float = DEFAULT_TIMEOUT,
                 session_ttl: float = SESSION_TTL, max_sessions: int = MAX_SESSIONS, poll_interval: float = 0.25,
                 max_connections: int = DEFAULT_MAX_CONNECTIONS, header_deadline: float = DEFAULT_HEADER_DEADLINE,
                 body_deadline: float = DEFAULT_BODY_DEADLINE, first_byte_timeout: float = DEFAULT_FIRST_BYTE_TIMEOUT,
                 max_connections_per_ip: int = DEFAULT_MAX_CONNECTIONS_PER_IP,
                 allowed_hosts: Optional[Callable[[], Iterable[str]]] = None,
                 body_deadline_base: float = BODY_DEADLINE_BASE, body_deadline_rate: float = BODY_DEADLINE_RATE,
                 global_login_limit: int = GLOBAL_LOGIN_LIMIT) -> None:
        if not isinstance(password, str) or not password:
            raise ValueError("a non-empty password is required")
        self.host = host
        self._port = port
        self.web_root = web_root
        self.builtin_root = builtin_root
        self.timeout = timeout
        self.max_connections = max_connections
        self.max_connections_per_ip = max(1, int(max_connections_per_ip))
        self.first_byte_timeout = first_byte_timeout
        self.header_deadline = header_deadline
        self.body_deadline = body_deadline  # the ceiling for routes with big bodies (uploads)
        self._body_deadline_base = float(body_deadline_base)
        self._body_deadline_rate = float(body_deadline_rate)
        self._poll_interval = poll_interval  # also the worst-case delay of stop()
        self._allowed_hosts = allowed_hosts  # extra Host names (see `check_host`); None: only the built-in rules
        self._extra_hosts: FrozenSet[str] = frozenset()
        self._hosts_read_failing = False       # the last read raised (logged once until it recovers)
        self._hosts_truncated = False          # the last list was cut at MAX_EXTRA_HOSTS (warned once)
        self._extra_hosts_at: Optional[float] = None
        self._extra_hosts_lock = threading.Lock()
        self._clock = clock
        self._password_digest = hashlib.sha256(password.encode("utf-8", "surrogatepass")).digest()
        self.sessions = SessionStore(clock, ttl=session_ttl, cap=max_sessions)
        self.limiter = RateLimiter(clock, limit=5, window=60.0)
        self._global_limit = global_login_limit
        self.global_limiter = RateLimiter(clock, limit=global_login_limit, window=60.0)
        self.router = Router()  # built-ins first, so a caller route that collides raises ValueError
        self.router.add("POST", "/api/login", self._login, auth=False, max_body=LOGIN_MAX_BODY)
        self.router.add("POST", "/api/logout", self._logout)
        self.router.add("GET", "/api/ping", lambda req: Response(body={"ok": True}))
        self.router.copy_routes_from(router)
        self._httpd: Optional[_Server] = None
        self._thread: Optional[threading.Thread] = None
        self._lifecycle = threading.Lock()

    # -- lifecycle --------------------------------------------------------------------------------------------

    @property
    def active_connections(self) -> int:
        """Connections currently holding a slot (0 once every handler thread has returned its slot)."""
        httpd = self._httpd
        return httpd.active_connections if httpd is not None else 0

    @property
    def port(self) -> int:
        httpd = self._httpd
        return httpd.server_address[1] if httpd is not None else self._port

    def start(self) -> None:
        """Bind, listen and serve from a daemon thread. Raises OSError when the address cannot be bound."""
        with self._lifecycle:
            if self._httpd is not None:
                return
            self.sessions.clear()
            self.limiter.clear()
            self.global_limiter.clear()
            httpd = _Server((self.host, self._port), self)
            thread = threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": self._poll_interval}, name="alarmclock-http", daemon=True)
            self._httpd, self._thread = httpd, thread
            thread.start()
            log.debug("web server bound on %s:%d", self.host, httpd.server_address[1])

    def stop(self) -> None:
        with self._lifecycle:
            httpd, thread = self._httpd, self._thread
            if httpd is None:
                return
            self._httpd = self._thread = None
            self._port = httpd.server_address[1]
            httpd.shutdown()
            httpd.server_close()
            httpd.close_connections()
            if thread is not None:
                thread.join(5)
            self.sessions.clear()
            self.limiter.clear()
            self.global_limiter.clear()
            log.info("web server stopped")

    # -- seams and checks -------------------------------------------------------------------------------------

    def resolve_client_ip(self, client_address: Any) -> str:
        """The peer's socket address; never a header. Overridable (tests patch it)."""
        return str(client_address[0])

    def body_deadline_for(self, max_body: int) -> float:
        """Seconds a route may take to deliver its body: `min(body_deadline, 10 + max_body / 50_000)`. A login or a small
        JSON body gets about 10 s, so a client that drips one cannot hold a connection slot for minutes; a route that
        takes big bodies (uploads) keeps up to the ceiling."""
        return min(self.body_deadline, self._body_deadline_base + max(0, max_body) / self._body_deadline_rate)

    def _password_ok(self, candidate: bytes) -> bool:
        return hmac.compare_digest(hashlib.sha256(candidate).digest(), self._password_digest)

    def _bearer_ok(self, token: str) -> bool:
        """The header value arrives decoded as Latin-1, so encoding it back gives the client's own bytes (UTF-8 from
        curl or a browser). A client that sent real Latin-1 characters is matched through their UTF-8 form, the way the
        password is stored and compared at login."""
        raw = token.encode("latin-1", "replace")
        if self._password_ok(raw):
            return True
        alt = token.encode("utf-8", "surrogatepass")
        return alt != raw and self._password_ok(alt)

    def _limited(self, ip: str) -> None:
        wait = self.limiter.retry_after(rate_key(ip)) or self.global_limiter.retry_after(GLOBAL_KEY)
        if wait:
            raise HttpError(429, "rate_limited", "Too many failed attempts; try again later", {"Retry-After": str(wait)})

    def _failed(self, ip: str) -> None:
        count = self.limiter.record_failure(rate_key(ip))
        if count == 1:
            log.info("web server: failed authentication from %s", ip)
        elif count == 5:
            log.warning("web server: %s is locked out for a minute after 5 failed attempts", ip)
        if self.global_limiter.record_failure(GLOBAL_KEY) == self._global_limit:
            log.warning("web server: %d failed password attempts within a minute: password attempts are refused for a "
                        "minute (a valid session still works)", self._global_limit)

    def authenticate(self, headers: Any, ip: str) -> str:
        """Return "bearer" or "cookie"; raise HttpError 401 or 429."""
        authorization = headers.get("Authorization")
        if authorization is not None:
            scheme, _, token = authorization.strip(ASCII_BLANKS).partition(" ")
            if scheme.lower() == "bearer":
                self._limited(ip)  # while limited even a correct guess is refused
                if self._bearer_ok(token.strip(ASCII_BLANKS)):
                    return "bearer"
                self._failed(ip)
                raise HttpError(401, "unauthorized", "Invalid credentials")
        if any(self.sessions.valid(token) for token in cookie_values(headers.get("Cookie"), SESSION_COOKIE)):
            return "cookie"
        raise HttpError(401, "unauthorized", "Authentication required")

    def extra_hosts(self) -> FrozenSet[str]:
        """The extra Host names from the `allowed_hosts` callable: normalised, de-duplicated, at most MAX_EXTRA_HOSTS (more
        are ignored, with one warning), cached for HOST_CACHE_SECONDS. Fails closed: a callable that raises means NO
        extra names until a read works again (the built-in names keep working); the refresh time is stamped anyway, so a
        broken settings store is neither hammered nor logged more than once. The parsing runs outside the lock."""
        if self._allowed_hosts is None:
            return frozenset()
        with self._extra_hosts_lock:
            now = self._clock()
            due = self._extra_hosts_at is None or now - self._extra_hosts_at >= HOST_CACHE_SECONDS or now < self._extra_hosts_at
            if not due:
                return self._extra_hosts
            self._extra_hosts_at = now          # claimed: other requests use the old set while this one reads
        failed = truncated = False
        names: FrozenSet[str] = frozenset()
        try:
            listed = normalise_host_names(self._allowed_hosts(), MAX_EXTRA_HOSTS + 1)
            truncated = len(listed) > MAX_EXTRA_HOSTS
            names = frozenset(listed[:MAX_EXTRA_HOSTS])
        except Exception as exc:  # noqa: BLE001
            failed = True
            if not self._hosts_read_failing:
                log.warning("web server: cannot read the allowed host names (%s); only the built-in names are accepted "
                            "until it works again", type(exc).__name__)
        with self._extra_hosts_lock:
            self._extra_hosts = names
            self._hosts_read_failing = failed
            if truncated and not self._hosts_truncated:
                log.warning("web server: more than %d extra host names are configured; the rest are ignored", MAX_EXTRA_HOSTS)
            self._hosts_truncated = truncated
            return names

    def check_host(self, headers: Any, version: str = "HTTP/1.1") -> None:
        """Raise 400 for a repeated, malformed or (HTTP/1.1) missing Host header and 421 `bad_host` for a name that is not
        an IP literal, `localhost`, this machine's own name or an extra allowed name."""
        close = {"Connection": "close"}
        values = headers.get_all("Host") if hasattr(headers, "get_all") else None
        if values is None:
            single = headers.get("Host")
            values = [] if single is None else [single]
        if len(values) > 1:
            raise HttpError(400, "bad_request", "Multiple Host headers", close)
        if not values:
            if version in ("HTTP/1.0", "HTTP/0.9"):
                return
            raise HttpError(400, "bad_request", "A Host header is required", close)
        host = parse_host(values[0])
        if host is None:
            raise HttpError(400, "bad_request", "Invalid Host header", close)
        if not host_allowed(host, self.extra_hosts(), own_host_names()):
            log.debug("web server: refused Host %r", host[:80])
            raise HttpError(421, "bad_host", "This Host name is not allowed; add it to the add-on setting "
                            "'Extra host names for the web UI'", close)

    @staticmethod
    def check_origin(headers: Any) -> None:
        origin = headers.get("Origin")
        if origin is None:
            return
        host = (headers.get("Host") or "").strip().lower()
        try:
            origin_host = urlsplit(origin.strip()).netloc.lower()
        except ValueError:
            origin_host = ""
        if not host or origin_host != host:
            raise HttpError(403, "bad_origin", "Origin does not match Host")

    # -- built-in routes --------------------------------------------------------------------------------------

    def _cookie(self, token: str, max_age: int) -> str:
        return "%s=%s; HttpOnly; SameSite=Strict; Path=/; Max-Age=%d" % (SESSION_COOKIE, token, max_age)

    def _login(self, req: Request) -> Response:
        self._limited(req.client_ip)
        data = req.json()
        password = data.get("password") if isinstance(data, dict) else None
        if isinstance(password, str) and self._password_ok(password.encode("utf-8", "surrogatepass")):
            self.limiter.reset(rate_key(req.client_ip))
            for old in cookie_values(req.headers.get("Cookie"), SESSION_COOKIE):
                self.sessions.revoke(old)
            token = self.sessions.create()
            return Response(body={"ok": True}, headers={"Set-Cookie": self._cookie(token, int(self.sessions.ttl))})
        self._failed(req.client_ip)
        raise HttpError(401, "unauthorized", "Wrong password")

    def _logout(self, req: Request) -> Response:
        for old in cookie_values(req.headers.get("Cookie"), SESSION_COOKIE):
            self.sessions.revoke(old)
        return Response(body={"ok": True}, headers={"Set-Cookie": self._cookie("", 0)})

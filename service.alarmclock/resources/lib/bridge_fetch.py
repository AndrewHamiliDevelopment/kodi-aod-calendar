"""One `GET /v1/status` of the Claude agent bridge (contract: docs/claude-bridge-api.md): hard-bounded, and it never raises.

Not `ical_fetch`: that one accepts only calendars, cannot send a bearer header, forwards headers when it follows a redirect,
honours the proxy variables of the environment and has a loose total deadline. This one is written for a bearer token on a
trusted LAN:
 * the request is written by hand on a plain socket (or a TLS one for `https`, with certificate checks on), so no proxy
   variable, no redirect handler, no cookie jar and no library default can change what is sent. The only headers are `Host`
   (the host and port of the URL, exactly as stored: the bridge's `allowedHosts` must list that), `Authorization`,
   `Accept`, `Accept-Encoding: identity`, `User-Agent`, `Connection: close` and, when there is one, `If-None-Match`;
 * the path is the fixed `/v1/status` and there is no query string (`detail=summary` is the default);
 * a redirect (any 3xx but 304) is an error, never followed, so the token cannot be sent anywhere else;
 * the TOTAL time is `TOTAL_DEADLINE` seconds (connect, request, headers and body together). The socket timeout is set to the
   time that is left (at most `READ_SLICE`) before every single read and the abort flag is looked at each time, so neither a
   server that sends a byte now and then nor a Kodi shutdown can hold a fetch much past its limit. One thing cannot be
   interrupted from Python: the name lookup of a host name (an IP address needs none). The caller's watchdog covers it;
 * at most 64 KiB of body (the contract's cap; a declared `Content-Length` over it is refused before a byte is read) and
   about 16 KiB of headers;
 * the answer is parsed by `bridge_model.parse_snapshot`, which ignores unknown keys; only a small `Snapshot` leaves this
   module, never the body.

Secrets: the token is only ever written to the socket. No exception text, log line or result field contains it, because a
failure is reduced to a stable code (`bridge_model.REASONS`) and `str(exc)` is never used; a library error text can quote a
header value.
"""
from __future__ import annotations

import http.client
import io
import json
import re
import socket
import ssl
import time
from typing import Any, Callable, Optional
from urllib.parse import urlsplit

from resources.lib import bridge_model, config, log
from resources.lib.bridge_model import (
    ABORTED, BAD_RESPONSE, FORBIDDEN, INVALID_CONFIG, MISDIRECTED_HOST, RATE_LIMITED, REDIRECT_REFUSED, SERVER_ERROR, TIMEOUT,
    TLS_ERROR, TOO_LARGE, UNAUTHORIZED, UNREACHABLE, UNSUPPORTED_VERSION, Snapshot,
)

USER_AGENT = "service.alarmclock-claude/1 (Kodi add-on)"
STATUS_PATH = "/v1/status"
TOTAL_DEADLINE = 3.0               # seconds for the whole exchange
READ_SLICE = 0.25                  # the longest a single wait on the socket lasts: the abort flag is looked at this often
MAX_BODY_BYTES = 64 * 1024         # the contract's response cap
MAX_HEAD_BYTES = 16 * 1024         # status line and headers (a little more is read ahead into the buffer)
BODY_CHUNK = 4096
BODY_ALLOWANCE = 4 * MAX_BODY_BYTES   # raw bytes after the headers, chunk framing included; the body itself is capped exactly
RETRY_AFTER_MAX = 60               # seconds: a longer `Retry-After` is cut to this

OK, NOT_MODIFIED, ERROR = "ok", "not_modified", "error"

_ETAG = re.compile(r'(?:W/)?"[\x21\x23-\x7e]{1,128}"')       # RFC 9110: no `"` inside, so it cannot break out of a header


class FetchResult:
    """`kind` is "ok" (`snapshot` holds the status), "not_modified" (the ETag that was sent still matches) or "error"
    (`reason` is one of `bridge_model.REASONS`). `http_status` is the status line's number when there was one;
    `retry_after` the bounded seconds of a 429. `generated_at` is the snapshot's own time (`X-Generated-At`), a string of
    digits and `-:.TZ`. `elapsed` is how long the fetch took."""
    __slots__ = ("kind", "reason", "http_status", "retry_after", "snapshot", "etag", "generated_at", "elapsed")

    def __init__(self, kind: str, reason: Optional[str] = None, http_status: Optional[int] = None,
                 retry_after: Optional[int] = None, snapshot: Optional[Snapshot] = None, etag: Optional[str] = None,
                 generated_at: Optional[str] = None, elapsed: float = 0.0) -> None:
        self.kind, self.reason, self.http_status, self.retry_after = kind, reason, http_status, retry_after
        self.snapshot, self.etag, self.generated_at, self.elapsed = snapshot, etag, generated_at, elapsed

    @classmethod
    def failed(cls, reason: str, http_status: Optional[int] = None, retry_after: Optional[int] = None) -> "FetchResult":
        return cls(ERROR, reason, http_status, retry_after)

    def __repr__(self) -> str:                                  # never the snapshot, never the ETag
        return "FetchResult(%s%s%s)" % (self.kind, ", " + self.reason if self.reason else "",
                                        ", HTTP %d" % self.http_status if self.http_status else "")


def mask_url(url: object) -> str:
    """`scheme://host[:port]` of a bridge URL: the only form of it that is logged (no user info, path or query). Never
    raises."""
    try:
        parts = urlsplit(str(url))
        host = parts.hostname or "?"
        scheme = parts.scheme.lower() or "?"
        port = parts.port
    except Exception:  # noqa: BLE001
        return "<invalid url>"
    return "%s://%s%s" % (scheme, "[%s]" % host if ":" in host else host, ":%d" % port if port else "")


# --- the clock of one fetch -----------------------------------------------------------------------------------

class _Stop(Exception):
    """Internal control flow; deliberately not a ValueError or OSError, so no library code swallows it."""


class _Aborted(_Stop):
    pass


class _OutOfTime(_Stop):
    pass


class _TooBig(_Stop):
    pass


class _BadConfig(_Stop):
    pass


class _Budget:
    """The one clock of a fetch: how much time is left, and whether the caller wants it to stop."""

    def __init__(self, clock: Callable[[], float], end: float, should_abort: Optional[Callable[[], bool]]) -> None:
        self._clock, self._end, self._abort = clock, end, should_abort

    def remaining(self) -> float:
        """Seconds left; raises `_Aborted` when the caller asked to stop and `_OutOfTime` when there are none."""
        if self._abort is not None:
            try:
                wanted = bool(self._abort())
            except Exception:  # noqa: BLE001  (a broken flag must not decide)
                wanted = False
            if wanted:
                raise _Aborted()
        left = self._end - self._clock()
        if left <= 0:
            raise _OutOfTime()
        return left


class _Reader(io.RawIOBase):
    """What the response is read through: every `recv` waits at most `READ_SLICE` seconds, then the deadline and the abort
    flag are looked at again; every byte is counted against `limit` (headers and body together)."""

    def __init__(self, sock: socket.socket, budget: _Budget, limit: int) -> None:
        super().__init__()
        self._sock, self._budget, self._limit, self._total = sock, budget, limit, 0

    def readable(self) -> bool:
        return True

    def allow(self, more: int) -> None:
        """From here on `more` further bytes may be read (the headers are in; the body gets its own allowance)."""
        self._limit = self._total + more

    def readinto(self, buffer: Any) -> int:
        while True:
            self._sock.settimeout(min(self._budget.remaining(), READ_SLICE))
            try:
                count = self._sock.recv_into(buffer)
            except socket.timeout:
                continue
            self._total += count
            if self._total > self._limit:
                raise _TooBig()
            return count


class _ReaderSocket:
    """The one method `http.client.HTTPResponse` calls on its socket."""

    def __init__(self, reader: _Reader) -> None:
        self._reader = reader

    def makefile(self, mode: str = "rb", buffering: Any = None) -> io.BufferedReader:
        return io.BufferedReader(self._reader, BODY_CHUNK)


# --- the exchange -----------------------------------------------------------------------------------------------

def _connect(scheme: str, host: str, port: int, budget: _Budget) -> socket.socket:
    """A connected socket (TLS-wrapped for https). Every address gets an equal share of the time that is left."""
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)    # blocking and not interruptible (see the docstring)
    last: Optional[BaseException] = None
    for index, (family, kind, proto, _canonical, address) in enumerate(infos):
        sock = None
        try:
            sock = socket.socket(family, kind, proto)
            sock.settimeout(budget.remaining() / (len(infos) - index))
            sock.connect(address)
            if scheme == "https":
                sock.settimeout(budget.remaining())
                sock = ssl.create_default_context().wrap_socket(sock, server_hostname=host)
            return sock
        except _Stop:
            _close(sock)
            raise
        except (OSError, ValueError) as exc:        # ssl.CertificateError is a ValueError
            _close(sock)
            last = exc
            if isinstance(exc, ssl.SSLError) or isinstance(exc, ValueError):
                raise                               # a TLS failure is not helped by another address
    raise last if last is not None else OSError("no address")


def _close(sock: Optional[socket.socket]) -> None:
    try:
        if sock is not None:
            sock.close()
    except OSError:
        pass


def _request(host_header: str, token: str, etag: Optional[str]) -> bytes:
    lines = ["GET %s HTTP/1.1" % STATUS_PATH, "Host: %s" % host_header, "Authorization: Bearer %s" % token,
             "Accept: application/json", "Accept-Encoding: identity", "User-Agent: %s" % USER_AGENT, "Connection: close"]
    if etag:
        lines.append("If-None-Match: %s" % etag)
    return ("\r\n".join(lines) + "\r\n\r\n").encode("ascii")


def _retry_after(value: Optional[str]) -> Optional[int]:
    """`Retry-After` as whole seconds, 1 to RETRY_AFTER_MAX, or None (the HTTP-date form is not used by the bridge)."""
    text = (value or "").strip()
    if not text.isascii() or not text.isdigit() or len(text) > 6:
        return None
    return max(1, min(RETRY_AFTER_MAX, int(text)))


def _answer(response: http.client.HTTPResponse, etag: Optional[str]) -> FetchResult:
    status = response.status
    stamp = bridge_model.clean_stamp(response.getheader("X-Generated-At"))
    if status == 304:                                   # only meaningful when a validator was sent
        if etag is None:
            return FetchResult.failed(BAD_RESPONSE, status)
        return FetchResult(NOT_MODIFIED, http_status=status, etag=etag, generated_at=stamp)
    if status != 200:
        if 300 <= status < 400:
            return FetchResult.failed(REDIRECT_REFUSED, status)
        if status == 401:
            return FetchResult.failed(UNAUTHORIZED, status)
        if status == 403:
            return FetchResult.failed(FORBIDDEN, status)
        if status == 421:
            return FetchResult.failed(MISDIRECTED_HOST, status)
        if status == 429:
            return FetchResult.failed(RATE_LIMITED, status, _retry_after(response.getheader("Retry-After")))
        if 500 <= status < 600:
            return FetchResult.failed(SERVER_ERROR, status)
        return FetchResult.failed(BAD_RESPONSE, status)
    if response.length is not None and response.length > MAX_BODY_BYTES:
        raise _TooBig()
    chunks, total = [], 0
    while True:
        part = response.read(BODY_CHUNK)
        if not part:
            break
        total += len(part)
        if total > MAX_BODY_BYTES:
            raise _TooBig()
        chunks.append(part)
    try:
        data = json.loads(b"".join(chunks).decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        return FetchResult.failed(BAD_RESPONSE, status)
    try:
        snapshot = bridge_model.parse_snapshot(data)
    except bridge_model.VersionError:
        return FetchResult.failed(UNSUPPORTED_VERSION, status)
    except bridge_model.ShapeError:
        return FetchResult.failed(BAD_RESPONSE, status)
    fresh_etag = response.getheader("ETag")
    return FetchResult(OK, http_status=status, snapshot=snapshot,
                       etag=fresh_etag if fresh_etag and _ETAG.fullmatch(fresh_etag) else None,
                       generated_at=stamp or snapshot.generated_at)


def _exchange(url: str, token: str, etag: Optional[str], should_abort: Optional[Callable[[], bool]],
              clock: Callable[[], float], deadline: float) -> FetchResult:
    try:
        stored = config.normalize_bridge_url(url)
        clean = config.normalize_bridge_token(token)
    except ValueError:
        raise _BadConfig() from None
    if not stored or not clean or clean != token:
        raise _BadConfig()
    parts = urlsplit(stored)
    https = parts.scheme == "https"
    sent_etag = etag if isinstance(etag, str) and _ETAG.fullmatch(etag) else None
    budget = _Budget(clock, clock() + deadline, should_abort)
    sock = _connect(parts.scheme, parts.hostname, parts.port or (443 if https else 80), budget)
    try:
        sock.settimeout(budget.remaining())
        sock.sendall(_request(parts.netloc, token, sent_etag))
        reader = _Reader(sock, budget, MAX_HEAD_BYTES + BODY_CHUNK)      # the slack is the buffer's read-ahead
        response = http.client.HTTPResponse(_ReaderSocket(reader), method="GET")
        try:
            response.begin()
            reader.allow(BODY_ALLOWANCE)
            return _answer(response, sent_etag)
        finally:
            response.close()
    finally:
        _close(sock)


def _classify(exc: BaseException) -> str:
    """A failure code for an exception, by type only: `str(exc)` can quote a request header."""
    if isinstance(exc, (ssl.SSLError, ssl.CertificateError)):
        return TLS_ERROR
    if isinstance(exc, (socket.timeout, TimeoutError)):
        return TIMEOUT
    if isinstance(exc, http.client.HTTPException):
        return BAD_RESPONSE
    if isinstance(exc, OSError):                        # refused, reset, no route, unknown name
        return UNREACHABLE
    return BAD_RESPONSE


def fetch(url: str, token: str, etag: Optional[str] = None, should_abort: Optional[Callable[[], bool]] = None,
          clock: Callable[[], float] = time.monotonic, deadline: float = TOTAL_DEADLINE) -> FetchResult:
    """Ask the bridge at `url` (as stored by `config.normalize_bridge_url`) for its status with `token`. `etag` is the one
    of the last answer (a 304 then means "unchanged"). `should_abort` is asked before every read. Never raises: a problem
    is `FetchResult(error, reason)`."""
    started = clock()
    try:
        result = _exchange(url, token, etag, should_abort, clock, deadline)
    except _Aborted:
        result = FetchResult.failed(ABORTED)
    except _OutOfTime:
        result = FetchResult.failed(TIMEOUT)
    except _TooBig:
        result = FetchResult.failed(TOO_LARGE)
    except _BadConfig:
        result = FetchResult.failed(INVALID_CONFIG)
    except Exception as exc:  # noqa: BLE001
        reason = _classify(exc)
        if reason == BAD_RESPONSE and not isinstance(exc, (http.client.HTTPException, ValueError)):
            log.debug("claude bridge fetch: unexpected %s", type(exc).__name__)
        result = FetchResult.failed(reason)
    result.elapsed = max(0.0, clock() - started)
    return result

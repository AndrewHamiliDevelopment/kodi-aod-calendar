"""Download one iCal feed over HTTP(S): bounded in time, size and redirects, and never raises.

Feed URLs of private calendars carry a secret token, so nothing in this module (errors, log lines, exception text)
ever contains the URL: `mask_url` gives the only form that may be logged (scheme and host), and every failure is
reduced to a short fixed phrase such as "HTTP 404", "timed out" or "DNS lookup failed".

Limits: connect/read timeout 10 s per socket operation, 30 s in total (redirects included), at most 5 MB of body,
at most 3 redirects, and only http and https (also for a redirect target). LAN addresses are allowed. A stored
ETag / Last-Modified is sent as If-None-Match / If-Modified-Since; a 304 answer is `not_modified`.
The body is read in chunks and `should_abort` is asked between chunks, so a shutdown does not wait for a slow feed.
"""
from __future__ import annotations

import http.client
import socket
import ssl
import time
import urllib.error
import urllib.request
from typing import Callable, Optional
from urllib.parse import urljoin, urlsplit

USER_AGENT = "service.alarmclock-ical/1 (Kodi add-on; iCalendar feed reader)"
CONNECT_TIMEOUT = 10.0
TOTAL_TIMEOUT = 30.0
MAX_BYTES = 5 * 1024 * 1024
MAX_REDIRECTS = 3
CHUNK = 65536
ALLOWED_SCHEMES = ("http", "https")
_REDIRECT_CODES = (301, 302, 303, 307, 308)

OK, NOT_MODIFIED, ERROR = "ok", "not_modified", "error"


class FetchResult:
    """`status` is "ok" (`text` holds the document), "not_modified" or "error" (`error` is a short phrase)."""
    __slots__ = ("status", "text", "etag", "last_modified", "error")

    def __init__(self, status: str, text: str = "", etag: Optional[str] = None, last_modified: Optional[str] = None,
                 error: Optional[str] = None) -> None:
        self.status, self.text, self.etag, self.last_modified, self.error = status, text, etag, last_modified, error

    @classmethod
    def failed(cls, message: str) -> "FetchResult":
        return cls(ERROR, error=message)

    def __repr__(self) -> str:                  # never the body, never a URL
        return "FetchResult(%s%s)" % (self.status, ", " + self.error if self.error else "")


def mask_url(url: object) -> str:
    """`scheme://host` of a feed URL: the only form of it that may be logged (no path, query, user info or port)."""
    try:
        parts = urlsplit(str(url))
        host = parts.hostname or "?"
        scheme = parts.scheme.lower() or "?"
    except Exception:  # noqa: BLE001
        return "<invalid url>"
    return "%s://%s" % (scheme, "[%s]" % host if ":" in host else host)


class _Abort(Exception):
    pass


class _Failure(Exception):
    """An expected failure with the phrase to report."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Redirects are followed by hand so every hop is counted and checked."""

    def redirect_request(self, *args, **kwargs):  # noqa: D102
        return None


def _describe(exc: BaseException) -> str:
    """A fixed phrase for an exception; never `str(exc)` (it can contain the URL)."""
    if isinstance(exc, urllib.error.URLError) and not isinstance(exc, urllib.error.HTTPError):
        reason = exc.reason
        if isinstance(reason, BaseException):
            exc = reason
        else:
            return "connection failed"
    if isinstance(exc, (socket.timeout, TimeoutError)):
        return "timed out"
    if isinstance(exc, socket.gaierror):
        return "DNS lookup failed"
    if isinstance(exc, ConnectionRefusedError):
        return "connection refused"
    if isinstance(exc, (ssl.SSLError, ssl.CertificateError)):
        return "TLS error"
    if isinstance(exc, ConnectionError):
        return "connection lost"
    if isinstance(exc, http.client.InvalidURL):
        return "invalid URL"
    if isinstance(exc, http.client.HTTPException):
        return "invalid response"
    if isinstance(exc, (ValueError, UnicodeError)):
        return "invalid URL"
    if isinstance(exc, OSError):
        return "network error"
    return "fetch failed"


def _build_opener() -> urllib.request.OpenerDirector:
    return urllib.request.build_opener(_NoRedirect)


def _looks_like_ical(text: str) -> bool:
    return "BEGIN:VCALENDAR" in text[:4096].upper()


def fetch(url: str, etag: Optional[str] = None, last_modified: Optional[str] = None,
          should_abort: Optional[Callable[[], bool]] = None, opener: Optional[urllib.request.OpenerDirector] = None,
          clock: Callable[[], float] = time.monotonic) -> FetchResult:
    """Download `url`. Never raises; a failure is `FetchResult(error=<short phrase>)`."""
    try:
        return _fetch(url, etag, last_modified, should_abort, opener or _build_opener(), clock)
    except _Abort:
        return FetchResult.failed("aborted")
    except _Failure as exc:
        return FetchResult.failed(str(exc))
    except Exception as exc:  # noqa: BLE001
        return FetchResult.failed(_describe(exc))


def _fetch(url, etag, last_modified, should_abort, opener, clock) -> FetchResult:
    deadline = clock() + TOTAL_TIMEOUT
    headers = {"User-Agent": USER_AGENT, "Accept": "text/calendar, text/plain;q=0.5, */*;q=0.1"}
    if etag:
        headers["If-None-Match"] = etag
    if last_modified:
        headers["If-Modified-Since"] = last_modified
    current = url
    for _hop in range(MAX_REDIRECTS + 1):
        if urlsplit(current).scheme.lower() not in ALLOWED_SCHEMES:
            raise _Failure("unsupported URL scheme")
        remaining = deadline - clock()
        if remaining <= 0:
            raise _Failure("timed out")
        if should_abort is not None and should_abort():
            raise _Abort()
        request = urllib.request.Request(current, headers=headers)
        try:
            response = opener.open(request, timeout=min(CONNECT_TIMEOUT, remaining))
        except urllib.error.HTTPError as exc:
            code = exc.code
            location = exc.headers.get("Location") if exc.headers is not None else None
            exc.close()
            if code == 304 and (etag or last_modified):
                return FetchResult(NOT_MODIFIED, etag=etag, last_modified=last_modified)
            if code in _REDIRECT_CODES:
                if not location:
                    raise _Failure("redirect without a location")
                current = urljoin(current, location.strip())
                continue
            raise _Failure("HTTP %d" % code)
        try:
            return _read(response, deadline, should_abort, clock)
        finally:
            response.close()
    raise _Failure("too many redirects")


def _read(response, deadline: float, should_abort, clock) -> FetchResult:
    status = getattr(response, "status", None) or response.getcode()
    if status != 200:
        raise _Failure("HTTP %s" % status)
    declared = response.headers.get("Content-Length")
    try:
        if declared is not None and int(declared) > MAX_BYTES:
            raise _Failure("feed too large")
    except ValueError:
        pass
    chunks = []
    total = 0
    while True:
        if should_abort is not None and should_abort():
            raise _Abort()
        if clock() > deadline:
            raise _Failure("timed out")
        chunk = response.read(CHUNK)
        if not chunk:
            break
        total += len(chunk)
        if total > MAX_BYTES:
            raise _Failure("feed too large")
        chunks.append(chunk)
    data = b"".join(chunks)
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    text = data.decode("utf-8", errors="replace")
    if not _looks_like_ical(text):
        raise _Failure("not an iCalendar feed")
    return FetchResult(OK, text, etag=response.headers.get("ETag"), last_modified=response.headers.get("Last-Modified"))

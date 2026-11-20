"""Pure building blocks for the web server (`server.py`): no sockets, no Kodi modules.

Contains the request/response types, the router, the LAN check, the `Host` header rules, the login rate limiter,
the in-memory session store, static-path resolution and `Range` parsing. Everything here is deterministic given an injected clock, so
it is unit tested without a network.
"""
from __future__ import annotations

import io
import ipaddress
import json
import os
import re
import secrets
import socket
import threading
import time
from collections import OrderedDict
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, BinaryIO, Callable, Dict, Iterable, Iterator, List, Optional, Set, Tuple, Union
from urllib.parse import unquote

DEFAULT_MAX_BODY = 64 * 1024
ROUTE_METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE")
_PARAM = re.compile(r"^\{([A-Za-z_][A-Za-z0-9_]*)\}$")


class HttpError(Exception):
    """Raised by handlers (and the server) to answer with a JSON error body."""

    def __init__(self, status: int, code: str, message: str, headers: Optional[Dict[str, str]] = None) -> None:
        super().__init__("%d %s: %s" % (status, code, message))
        self.status = status
        self.code = code
        self.message = message
        self.headers = dict(headers or {})


class Headers(Mapping):
    """Read-only mapping with case-insensitive lookups; the first occurrence of a repeated header wins."""

    def __init__(self, items: Any = ()) -> None:
        self._d: Dict[str, Tuple[str, str]] = {}
        pairs = items.items() if hasattr(items, "items") else items
        for key, value in pairs:
            self._d.setdefault(str(key).lower(), (str(key), str(value)))

    def __getitem__(self, key: str) -> str:
        return self._d[str(key).lower()][1]

    def __iter__(self) -> Iterator[str]:
        return (name for name, _ in self._d.values())

    def __len__(self) -> int:
        return len(self._d)

    def __contains__(self, key: object) -> bool:
        return str(key).lower() in self._d


@dataclass
class Request:
    method: str
    path: str
    query: Dict[str, str]
    headers: Any  # Headers (a plain mapping is wrapped)
    content_length: int
    stream: BinaryIO
    params: Dict[str, str]
    client_ip: str
    max_body: int = DEFAULT_MAX_BODY
    _body: Optional[bytes] = field(default=None, init=False, repr=False)

    def __post_init__(self) -> None:
        if not isinstance(self.headers, Headers):
            self.headers = Headers(self.headers)

    def body(self) -> bytes:
        """Read the whole body (at most `max_body` bytes); cached, so safe to call twice."""
        if self._body is None:
            if self.content_length > self.max_body:
                raise HttpError(413, "payload_too_large", "Request body is too large")
            chunks: List[bytes] = []
            remaining = self.content_length
            while remaining > 0:
                chunk = self.stream.read(min(remaining, 65536))
                if not chunk:
                    raise HttpError(400, "bad_request", "Request body was shorter than Content-Length")
                chunks.append(chunk)
                remaining -= len(chunk)
            self._body = b"".join(chunks)
        return self._body

    def json(self) -> Union[dict, list]:
        """The body parsed as a UTF-8 JSON object or array; anything else is `HttpError(400, "bad_json")`.

        The request must declare `Content-Type: application/json` (parameters such as `charset=utf-8` are fine, the case
        is not significant), else `HttpError(415, "unsupported_media_type")` before a body byte is read: a cross-site
        HTML form can only send form and text types, so this keeps it from posting to a JSON route."""
        declared = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
        if declared != "application/json":
            raise HttpError(415, "unsupported_media_type", "Content-Type must be application/json")
        raw = self.body()
        if not raw:
            raise HttpError(400, "bad_json", "Request body is empty")

        def reject_constant(name: str) -> Any:
            raise ValueError(name)

        try:
            data = json.loads(raw.decode("utf-8"), parse_constant=reject_constant)
        except (UnicodeDecodeError, ValueError):
            raise HttpError(400, "bad_json", "Request body is not valid UTF-8 JSON") from None
        except RecursionError:
            raise HttpError(400, "bad_json", "Request body is nested too deeply") from None
        if not isinstance(data, (dict, list)):
            raise HttpError(400, "bad_json", "Request body must be a JSON object or array")
        return data


@dataclass
class Response:
    status: int = 200
    body: Union[bytes, dict, list, None] = None
    headers: Optional[Dict[str, str]] = None
    file_path: Optional[str] = None
    content_type: Optional[str] = None


Handler = Callable[[Request], Response]


@dataclass(frozen=True)
class Route:
    method: str
    pattern: str
    handler: Handler
    auth: bool
    max_body: int
    segments: Tuple[Tuple[bool, str], ...]  # (is_param, literal text or param name)

    @property
    def shape(self) -> Tuple[str, Tuple[Any, ...]]:
        return self.method, tuple(None if is_param else text for is_param, text in self.segments)


@dataclass
class Match:
    route: Optional[Route] = None
    params: Dict[str, str] = field(default_factory=dict)
    allowed: List[str] = field(default_factory=list)  # methods that would match the path (when `route` is None)


def _bad_segment(value: str) -> bool:
    return value in ("", ".", "..") or "/" in value or "\x00" in value


class Router:
    def __init__(self) -> None:
        self._routes: List[Route] = []
        self._shapes: set = set()

    def add(self, method: str, pattern: str, handler: Handler, *, auth: bool = True, max_body: int = DEFAULT_MAX_BODY) -> None:
        method = method.upper()
        if method not in ROUTE_METHODS:
            raise ValueError("unsupported method %r" % method)
        if not pattern.startswith("/") or len(pattern) < 2:
            raise ValueError("pattern must start with '/' and name a path: %r" % pattern)
        segments: List[Tuple[bool, str]] = []
        names = set()
        for part in pattern[1:].split("/"):
            if not part:
                raise ValueError("empty path segment in %r" % pattern)
            if "{" in part or "}" in part:
                m = _PARAM.match(part)
                if not m:
                    raise ValueError("a {param} must be a whole path segment: %r" % pattern)
                if m.group(1) in names:
                    raise ValueError("duplicate parameter %r in %r" % (m.group(1), pattern))
                names.add(m.group(1))
                segments.append((True, m.group(1)))
            else:
                segments.append((False, part))
        route = Route(method, pattern, handler, bool(auth), int(max_body), tuple(segments))
        if route.shape in self._shapes:
            raise ValueError("route already registered: %s %s" % (method, pattern))
        self._shapes.add(route.shape)
        self._routes.append(route)

    @property
    def routes(self) -> List[Tuple[str, str, bool, int]]:
        return [(r.method, r.pattern, r.auth, r.max_body) for r in self._routes]

    def routes_requiring_auth(self) -> List[Tuple[str, str]]:
        return [(r.method, r.pattern) for r in self._routes if r.auth]

    def copy_routes_from(self, other: "Router") -> None:
        """Add every route of `other` (ValueError on a collision)."""
        for r in other._routes:
            self.add(r.method, r.pattern, r.handler, auth=r.auth, max_body=r.max_body)

    def resolve(self, method: str, raw_path: str) -> Match:
        """Match a still percent-encoded path. Params are decoded exactly once; a decoded value that is empty, `.`,
        `..` or contains `/` or NUL makes the whole path unmatched (so a handler never sees a traversal id)."""
        parts = raw_path[1:].split("/") if raw_path.startswith("/") else None
        if parts is None:
            return Match()
        best: Dict[str, Tuple[Tuple[int, ...], Route, Dict[str, str]]] = {}
        for route in self._routes:
            if len(route.segments) != len(parts):
                continue
            params: Dict[str, str] = {}
            ok = True
            for (is_param, text), part in zip(route.segments, parts):
                if is_param:
                    try:
                        value = unquote(part, errors="strict")
                    except UnicodeDecodeError:
                        ok = False
                        break
                    if _bad_segment(value):
                        ok = False
                        break
                    params[text] = value
                elif part != text:
                    ok = False
                    break
            if not ok:
                continue
            score = tuple(0 if is_param else 1 for is_param, _ in route.segments)
            current = best.get(route.method)
            if current is None or score > current[0]:
                best[route.method] = (score, route, params)
        if method in best:
            _, route, params = best[method]
            return Match(route, params)
        allowed = sorted(best)
        if "GET" in allowed:
            allowed.append("HEAD")
            allowed.sort()
        return Match(None, {}, allowed)


# ---------------------------------------------------------------- LAN check

_V4_LAN = [ipaddress.ip_network(n) for n in ("127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16")]
_V6_LAN = [ipaddress.ip_network(n) for n in ("::1/128", "fe80::/10", "fc00::/7")]


def is_lan_ip(ip: Any) -> bool:
    """True for loopback, RFC1918, link-local and IPv6 unique-local addresses (and IPv4-mapped forms of them)."""
    if not isinstance(ip, str):
        return False
    text = ip.split("%", 1)[0] if ":" in ip else ip  # drop an IPv6 zone id such as fe80::1%eth0
    try:
        addr = ipaddress.ip_address(text)
    except ValueError:
        return False
    if addr.version == 6 and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    nets = _V4_LAN if addr.version == 4 else _V6_LAN
    return any(addr in net for net in nets)


# ---------------------------------------------------------------- Host header (DNS-rebinding defence)

_HOST_CHARS = re.compile(r"[A-Za-z0-9._\-\[\]:%]+")
_HOST_LABEL = re.compile(r"[a-z0-9_](?:[a-z0-9_-]{0,61}[a-z0-9_])?")
MAX_HOST_CHARS = 255


def _port_ok(port: str) -> bool:
    return port == "" or (port.isascii() and port.isdigit() and len(port) <= 5 and int(port) <= 65535)


def parse_host(value: Any) -> Optional[str]:
    """The host of a `Host` header value, normalised (port stripped, IPv6 brackets removed and compressed, lower-cased,
    one trailing dot removed), or None when the value is malformed: empty, longer than 255 characters, anything but
    letters, digits and `._-[]:%`, a bad port, a bad bracketed or dotted-number literal, an empty or over-long label."""
    if not isinstance(value, str):
        return None
    text = value.strip(" \t")
    if not text or len(text) > MAX_HOST_CHARS or not text.isascii() or _HOST_CHARS.fullmatch(text) is None:
        return None
    if text.startswith("["):
        end = text.find("]")
        if end < 0:
            return None
        rest = text[end + 1:]
        if rest and not (rest.startswith(":") and _port_ok(rest[1:])):
            return None
        try:
            return str(ipaddress.IPv6Address(text[1:end].split("%", 1)[0]))
        except ValueError:
            return None
    if text.count(":") > 1:  # a bare IPv6 literal (not valid in a Host header, but harmless) or garbage
        try:
            return str(ipaddress.IPv6Address(text.split("%", 1)[0]))
        except ValueError:
            return None
    name, sep, port = text.partition(":")
    if sep and not _port_ok(port):
        return None
    name = name.lower()
    if name.endswith("."):
        name = name[:-1]
    if not name or len(name) > 253:
        return None
    if re.fullmatch(r"[0-9.]+", name):
        try:
            return str(ipaddress.IPv4Address(name))
        except ValueError:
            return None
    if any(_HOST_LABEL.fullmatch(label) is None for label in name.split(".")):
        return None
    return name


def is_ip_literal(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return False


MAX_EXTRA_HOSTS = 64          # extra allowed names kept; more are ignored
MAX_HOST_SCAN = 1024          # raw entries looked at when normalising a list (a bound on the work, not on the result)
MAX_HOST_NAME = 253           # a longer entry cannot be a host name


def normalise_host_names(items: Iterable[Any], limit: int = MAX_EXTRA_HOSTS) -> List[str]:
    """Names as `parse_host` returns them, in first-seen order, without duplicates (a set does the lookups), at most
    `limit` of them. Empty, over-long, malformed and non-text entries are skipped. Looks at no more than MAX_HOST_SCAN
    entries and stops at `limit`, so a huge list costs a bounded amount of work."""
    out: List[str] = []
    seen: Set[str] = set()
    for scanned, item in enumerate(items):
        if scanned >= MAX_HOST_SCAN or len(out) >= limit:
            break
        if not isinstance(item, str) or not item or len(item) > MAX_HOST_NAME:
            continue
        host = parse_host(item)
        if host is not None and host not in seen:
            seen.add(host)
            out.append(host)
    return out


def parse_host_list(text: Any, limit: int = MAX_EXTRA_HOSTS) -> List[str]:
    """The names of a comma (or space) separated settings value: normalised like a Host header (a port is dropped),
    lower-cased, empty, over-long and malformed entries skipped, duplicates removed (first one wins), at most `limit`
    names (the service asks for one more than it keeps, to notice that the list was cut)."""
    if not isinstance(text, str):
        return []
    return normalise_host_names(re.split(r"[,;\s]+", text), limit)


def own_host_names(hostname: Optional[str] = None) -> Set[str]:
    """This machine's own names: its host name lower-cased, with and without a `.local` suffix."""
    try:
        name = (socket.gethostname() if hostname is None else hostname) or ""
    except Exception:  # noqa: BLE001
        name = ""
    host = parse_host(name)
    if host is None:
        return set()
    bare = host[:-len(".local")] if host.endswith(".local") else host
    return {bare, bare + ".local"} if bare else set()


def host_allowed(host: str, extra: Iterable[str] = (), own: Optional[Iterable[str]] = None) -> bool:
    """`host` is a `parse_host` result: an IP literal, `localhost`, one of this machine's own names or an extra name."""
    if is_ip_literal(host) or host == "localhost":
        return True
    extra_set = extra if isinstance(extra, frozenset) else frozenset(extra)
    own_set = own if isinstance(own, frozenset) else frozenset(own if own is not None else own_host_names())
    return host in own_set or host in extra_set


# ---------------------------------------------------------------- login rate limiter and sessions

class RateLimiter:
    """Per-key failure counter: `limit` failures inside a `window` (measured from the first failure) block the key
    until the window has passed. The table is bounded."""

    def __init__(self, clock: Callable[[], float] = time.monotonic, limit: int = 5, window: float = 60.0, max_entries: int = 1024) -> None:
        self._clock = clock
        self._limit = limit
        self._window = float(window)
        self._max = max_entries
        self._entries: "OrderedDict[str, Tuple[float, int]]" = OrderedDict()  # key -> (window start, failures)
        self._lock = threading.Lock()

    def __len__(self) -> int:
        with self._lock:
            return len(self._entries)

    def retry_after(self, key: str) -> int:
        """Seconds to wait before another attempt (0 when allowed)."""
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                return 0
            start, count = entry
            left = start + self._window - self._clock()
            if left <= 0:
                del self._entries[key]
                return 0
            if count < self._limit:
                return 0
            return max(1, int(left + 0.999999))

    def record_failure(self, key: str) -> int:
        """Count one failure; returns the failures in the current window."""
        with self._lock:
            now = self._clock()
            entry = self._entries.get(key)
            if entry is None or now - entry[0] >= self._window:
                self._entries[key] = (now, 1)
                self._entries.move_to_end(key)
            else:
                self._entries[key] = (entry[0], entry[1] + 1)
            count = self._entries[key][1]
            if len(self._entries) > self._max:
                for stale in [k for k, (start, _) in self._entries.items() if now - start >= self._window]:
                    del self._entries[stale]
                while len(self._entries) > self._max:
                    self._entries.popitem(last=False)
            return count

    def reset(self, key: str) -> None:
        with self._lock:
            self._entries.pop(key, None)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()


class SessionStore:
    """In-memory random session tokens: bounded (oldest evicted) and expiring by age."""

    def __init__(self, clock: Callable[[], float] = time.monotonic, ttl: float = 12 * 3600, cap: int = 32) -> None:
        self._clock = clock
        self.ttl = ttl
        self._cap = cap
        self._sessions: "OrderedDict[str, float]" = OrderedDict()  # token -> creation time, oldest first
        self._lock = threading.Lock()

    def __len__(self) -> int:
        with self._lock:
            return len(self._sessions)

    def _purge(self, now: float) -> None:
        while self._sessions:
            token, created = next(iter(self._sessions.items()))
            if now - created < self.ttl:
                break
            del self._sessions[token]

    def create(self) -> str:
        token = secrets.token_urlsafe(32)
        with self._lock:
            now = self._clock()
            self._purge(now)
            while len(self._sessions) >= self._cap:
                self._sessions.popitem(last=False)
            self._sessions[token] = now
        return token

    def valid(self, token: Optional[str]) -> bool:
        if not token:
            return False
        with self._lock:
            created = self._sessions.get(token)
            if created is None:
                return False
            if self._clock() - created >= self.ttl:
                del self._sessions[token]
                return False
            return True

    def revoke(self, token: Optional[str]) -> None:
        with self._lock:
            self._sessions.pop(token, None)  # type: ignore[arg-type]

    def clear(self) -> None:
        with self._lock:
            self._sessions.clear()


def cookie_values(header: Optional[str], name: str) -> List[str]:
    """Every value of the cookie `name` in a `Cookie` header, in order (no exceptions on garbage)."""
    if not header:
        return []
    values = []
    for part in header.split(";"):
        key, sep, value = part.strip().partition("=")
        if sep and key == name:
            values.append(value)
    return values


def cookie_value(header: Optional[str], name: str) -> Optional[str]:
    """The first value of the cookie `name`, or None."""
    values = cookie_values(header, name)
    return values[0] if values else None


def rate_key(ip: str) -> str:
    """The rate-limiter key: IPv6 clients share one budget per /64 (one host owns a whole /64 of addresses);
    IPv4 and IPv4-mapped IPv6 stay per address; anything unparsable is its own key."""
    text = ip.split("%", 1)[0] if ":" in ip else ip
    try:
        addr = ipaddress.ip_address(text)
    except ValueError:
        return ip
    if addr.version == 6:
        if addr.ipv4_mapped is not None:
            return str(addr.ipv4_mapped)
        return str(ipaddress.ip_network("%s/64" % addr, strict=False))
    return str(addr)


# ---------------------------------------------------------------- static files, MIME, ranges

MIME_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".htm": "text/html; charset=utf-8",
    ".js": "text/javascript",
    ".mjs": "text/javascript",
    ".css": "text/css",
    ".json": "application/json",
    ".png": "image/png",
    ".svg": "image/svg+xml",
    ".woff2": "font/woff2",
    ".ico": "image/x-icon",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".txt": "text/plain; charset=utf-8",
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
}


def mime_for(path: str) -> str:
    """Explicit table only (never the system's MIME database); unknown extensions are opaque bytes."""
    return MIME_TYPES.get(os.path.splitext(path)[1].lower(), "application/octet-stream")


def _inside(root: str, path: str) -> bool:
    return path == root or path.startswith(root.rstrip(os.sep) + os.sep)


def resolve_static(root: str, rel_raw: str, index: Optional[str] = "index.html") -> Optional[str]:
    """Map a still percent-encoded URL path (relative to the root, no leading slash) to a real regular file inside
    `root`, or None. Decoded once; `.`/`..`/dot-file segments, NUL, backslash and `:` are refused; symlinks are
    resolved with realpath and must stay inside the real root."""
    try:
        rel = unquote(rel_raw, errors="strict")
    except UnicodeDecodeError:
        return None
    if "\x00" in rel or "\\" in rel or ":" in rel:
        return None
    parts = rel.split("/")
    for i, part in enumerate(parts):
        if part.startswith("."):
            return None  # `.`, `..` and hidden files
        if part == "" and i != len(parts) - 1:
            return None  # `a//b`
    names = [p for p in parts if p]
    root_real = os.path.realpath(root)
    candidate = os.path.realpath(os.path.join(root_real, *names))
    if not _inside(root_real, candidate):
        return None
    if os.path.isdir(candidate):
        if not index:
            return None
        candidate = os.path.realpath(os.path.join(candidate, index))
        if not _inside(root_real, candidate):
            return None
    return candidate if os.path.isfile(candidate) else None


UNSATISFIABLE = object()
_RANGE = re.compile(r"^bytes=\s*([0-9]{0,18})-([0-9]{0,18})$", re.IGNORECASE)  # bounded: int() of a huge digit string can raise


def parse_range(header: str, size: int) -> Any:
    """Parse a single byte range. Returns `(start, end)` inclusive, `UNSATISFIABLE`, or None when the header must be
    ignored (malformed, wrong unit, multiple ranges, or end before start)."""
    m = _RANGE.match(header.strip())
    if not m:
        return None
    first, last = m.group(1), m.group(2)
    if not first and not last:
        return None
    if not first:  # suffix: the last n bytes
        n = int(last)
        if n == 0 or size == 0:
            return UNSATISFIABLE
        return max(0, size - n), size - 1
    start = int(first)
    if last and int(last) < start:
        return None
    if start >= size:
        return UNSATISFIABLE
    end = size - 1 if not last else min(int(last), size - 1)
    return start, end


class BodyReader(io.RawIOBase):
    """The request body, bounded to Content-Length; tracks how much the handler left unread.

    With a `deadline` (absolute, `time.monotonic()` based) and a `sock`, every read first shrinks the socket
    timeout to the time left (at most `idle`) and raises `socket.timeout` once the deadline has passed, so a
    client that drips the body cannot hold the connection past it. Reads use `read1` (one receive at most) so
    the deadline is re-checked between receives."""

    def __init__(self, raw: BinaryIO, length: int, sock: Any = None, deadline: Optional[float] = None, idle: Optional[float] = None) -> None:
        super().__init__()
        self._raw = raw
        self.remaining = length
        self._sock = sock
        self._deadline = deadline
        self._idle = idle

    def readable(self) -> bool:
        return True

    def readinto(self, buffer: Any) -> int:
        n = min(len(buffer), self.remaining)
        if n <= 0:
            return 0
        if self._deadline is not None and self._sock is not None:
            left = self._deadline - time.monotonic()
            if left <= 0:
                raise socket.timeout("request body deadline passed")
            self._sock.settimeout(min(self._idle, left) if self._idle else left)
        reader = getattr(self._raw, "read1", None) or self._raw.read
        data = reader(n)
        buffer[: len(data)] = data
        self.remaining -= len(data) if data else self.remaining  # EOF: nothing more will come
        return len(data)


class HeaderReader:
    """Wraps the connection's buffered reader while a request line and headers are read.

    Waiting for the first byte of a request (a new connection or an idle keep-alive one) is bounded by
    `first_byte` seconds (default: the per-receive idle timeout; the shorter of the two applies); from the first byte
    on, the *whole* request line plus headers must arrive within `deadline` seconds in total (a client dripping
    one header per second is cut off). `readline` is the only call http.server makes; everything else is
    delegated to the real reader."""

    def __init__(self, raw: BinaryIO, sock: Any, idle: float, deadline: float, first_byte: Optional[float] = None) -> None:
        self._raw = raw
        self._sock = sock
        self._idle = idle
        self._first = idle if first_byte is None else min(idle, first_byte)
        self._span = deadline
        self._deadline: Optional[float] = None
        self._waiting = True

    def begin_request(self) -> None:
        self._deadline = None
        self._waiting = True
        self._sock.settimeout(self._first)

    def end_headers(self) -> None:
        self._deadline = None
        self._waiting = False
        self._sock.settimeout(self._idle)

    def _arm(self) -> None:
        if self._deadline is None:
            self._sock.settimeout(self._first if self._waiting else self._idle)
            return
        left = self._deadline - time.monotonic()
        if left <= 0:
            raise socket.timeout("request header deadline passed")
        self._sock.settimeout(min(self._idle, left))

    def readline(self, limit: Optional[int] = -1) -> bytes:
        if limit is None or limit < 0:
            limit = 65537
        out = bytearray()
        while len(out) < limit:
            self._arm()
            available = self._raw.peek(1)  # at most one receive when the buffer is empty
            if not available:
                break  # EOF
            if self._waiting:
                self._waiting = False
                self._deadline = time.monotonic() + self._span
            room = limit - len(out)
            newline = available.find(b"\n", 0, room)
            take = newline + 1 if newline >= 0 else min(len(available), room)
            out += self._raw.read(take)  # served from the buffer: no receive
            if newline >= 0:
                break
        return bytes(out)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._raw, name)

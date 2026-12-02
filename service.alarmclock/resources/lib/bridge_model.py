"""What the Claude agent bridge says, reduced to what this add-on uses (contract: docs/claude-bridge-api.md, v1).

Pure: no I/O, no Kodi modules. Three things live here:
 * the stable failure codes of a fetch (`REASONS`) with the fixed sentences people see (`explain`): a code never carries the
   token, a URL path or any text from the bridge;
 * `parse_snapshot`, which reads a decoded `GET /v1/status` body into a small `Snapshot` and ignores every field it does
   not use (the contract says clients MUST ignore unknown keys), so nothing else from the bridge is kept;
 * `clean_text`, the one guard for every string that comes from the bridge: control characters and anything unprintable
   removed, `[` and `]` turned into parentheses (the music-band guard, `formats.neutralise_label`, so a value can never
   inject Kodi label markup), and a hard length cap.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlsplit

from resources.lib.aod import formats

SUPPORTED_MAJOR = 1

# --- failure codes ----------------------------------------------------------------------------------------

UNAUTHORIZED, FORBIDDEN, MISDIRECTED_HOST, RATE_LIMITED = "unauthorized", "forbidden", "misdirected_host", "rate_limited"
SERVER_ERROR, UNREACHABLE, TIMEOUT, BAD_RESPONSE = "server_error", "unreachable", "timeout", "bad_response"
TOO_LARGE, UNSUPPORTED_VERSION, REDIRECT_REFUSED = "too_large", "unsupported_version", "redirect_refused"
TLS_ERROR, ABORTED, INVALID_CONFIG = "tls_error", "aborted", "invalid_config"

REASONS = (UNAUTHORIZED, FORBIDDEN, MISDIRECTED_HOST, RATE_LIMITED, SERVER_ERROR, UNREACHABLE, TIMEOUT, BAD_RESPONSE,
           TOO_LARGE, UNSUPPORTED_VERSION, REDIRECT_REFUSED, TLS_ERROR, ABORTED, INVALID_CONFIG)
# A failure that retrying will not fix: the settings (or the add-on version) have to change. The TV shows `offline` for
# these at once (old data from before the problem would mislead), and they are retried only once a minute.
CONFIG_REASONS = (UNAUTHORIZED, FORBIDDEN, MISDIRECTED_HOST, UNSUPPORTED_VERSION, REDIRECT_REFUSED, INVALID_CONFIG)
# The bridge counts failed authentications per client and refuses EVERY request of a client that reaches its limit, so these
# two are never retried quickly.
AUTH_REASONS = (UNAUTHORIZED, FORBIDDEN)

_MESSAGES = {
    UNAUTHORIZED: "The bridge rejected the token (HTTP 401). Check the token.",
    FORBIDDEN: "The bridge refused the token's access level (HTTP 403).",
    MISDIRECTED_HOST: "The bridge refused the Host header (HTTP 421). The bridge's allowedHosts must list exactly this "
                      "host:port: %s",
    RATE_LIMITED: "The bridge is limiting the requests of this device (HTTP 429). Retrying later.",
    SERVER_ERROR: "The bridge reported an internal error (HTTP 5xx).",
    UNREACHABLE: "The bridge cannot be reached (connection refused, no route or the name is unknown).",
    TIMEOUT: "The bridge did not answer in time.",
    BAD_RESPONSE: "The address answered, but not like a Claude agent bridge.",
    TOO_LARGE: "The answer was larger than the 64 KiB the bridge contract allows.",
    UNSUPPORTED_VERSION: "The bridge speaks a newer API version than this add-on understands. Update the add-on.",
    REDIRECT_REFUSED: "The address redirects somewhere else; redirects are never followed. Use the final address.",
    TLS_ERROR: "The secure connection failed (the certificate is not trusted or does not match the host).",
    ABORTED: "The check was cancelled.",
    INVALID_CONFIG: "Enter the bridge URL and the token first.",
}


def host_port(url: Any) -> str:
    """The `host[:port]` of a stored bridge URL, exactly what the fetcher sends as the Host header ("" if unreadable).
    Never contains anything but the host and port, so it may be shown and logged."""
    try:
        return urlsplit(str(url)).netloc.rsplit("@", 1)[-1]
    except ValueError:
        return ""


def explain(reason: Optional[str], url: Any = None) -> Optional[str]:
    """A fixed sentence for a failure code (None for no code). Contains no data from the bridge; for a 421 it names the
    host:port that was sent, which is the one thing the user has to copy into the bridge's `allowedHosts`."""
    if reason is None:
        return None
    text = _MESSAGES.get(reason)
    if text is None:
        return "The check failed."
    if reason == MISDIRECTED_HOST:
        return text % (host_port(url) or "written in the URL")
    return text


# --- the one guard for bridge text ------------------------------------------------------------------------

ALIAS_MAX = 24            # the contract: an alias is 1 to 24 code points
CODE_MAX = 32


def clean_text(value: Any, limit: int) -> str:
    """`value` as safe label text: "" for anything that is not a string; every character that is not printable (control
    characters, line breaks, lone surrogates, zero-width and format characters) becomes a space, runs of white space
    collapse, `[` and `]` become `(` and `)`, and the result is cut to `limit` characters."""
    if not isinstance(value, str):
        return ""
    text = "".join(ch if ch.isprintable() else " " for ch in value[:limit * 4 + 16])
    text = formats.neutralise_label(" ".join(text.split()))
    return text[:limit].rstrip()


# --- the snapshot -----------------------------------------------------------------------------------------

COUNT_KEYS = ("working", "needs_you", "idle", "done", "failed", "stopped")
# The order the TV shows agents in: the ones that need the user first (contract section 6.1, applied again here so the
# order does not depend on the bridge's sort).
STATE_ORDER = ("needs_you", "failed", "working", "done", "idle", "stopped")
SOURCE_STATUSES = ("ok", "degraded", "off", "error")
UNKNOWN_SOURCE = "unknown"
MAX_COUNT = 9999          # a count is clamped: the property stays small whatever the bridge says
MAX_ROWS = 200            # the contract's limits.maxAgents ceiling; rows beyond it are not looked at
KEEP_AGENTS = 12          # rows kept after sorting (the TV shows 3)


class ShapeError(ValueError):
    """The body is JSON but not a bridge status document."""


class VersionError(ShapeError):
    """The body declares a newer major version than this add-on understands."""


class Snapshot:
    """One parsed status. `counts` has the six state keys (clamped integers); `agents` is a list of `(alias, state)` in
    display order; `source` and `source_code` describe the bridge's own `cli` source."""
    __slots__ = ("counts", "agents", "source", "source_code", "generated_at")

    def __init__(self, counts: Dict[str, int], agents: List[Tuple[str, str]], source: str,
                 source_code: Optional[str], generated_at: Optional[str]) -> None:
        self.counts, self.agents, self.source = counts, agents, source
        self.source_code, self.generated_at = source_code, generated_at

    @property
    def total(self) -> int:
        return sum(self.counts.values())

    def __repr__(self) -> str:                                   # no alias, no code: only what is safe to log
        return "Snapshot(total=%d, source=%s)" % (self.total, self.source)


def clean_stamp(value: Any) -> Optional[str]:
    """An ISO UTC instant such as `2026-12-02T10:15:04.512Z`, as the bridge writes it, or None. Only digits and `-:.TZ`
    survive, so the value can be shown without any risk."""
    if not isinstance(value, str) or not 10 <= len(value) <= 40:
        return None
    if any(ch not in "0123456789-:.TZ" for ch in value) or value[4:5] != "-" or "T" not in value:
        return None
    return value


def parse_snapshot(data: Any) -> Snapshot:
    """Read a decoded `GET /v1/status` body. Raises `VersionError` for a newer major version and `ShapeError` for anything
    that is not a plausible v1 document (not an object, `v` not an integer, no `sources` object, no `counts` object with
    the six integer counts, no `agents` array). Unknown keys, unknown source names, unknown states and rows that are not
    objects are ignored; a missing or odd `sources.cli` is source status `unknown`."""
    if not isinstance(data, dict):
        raise ShapeError("not an object")
    version = data.get("v")
    if isinstance(version, bool) or not isinstance(version, int) or version < 1:
        raise ShapeError("no version")
    if version > SUPPORTED_MAJOR:
        raise VersionError("newer major version")
    sources, counts, agents = data.get("sources"), data.get("counts"), data.get("agents")
    if not isinstance(sources, dict) or not isinstance(counts, dict) or not isinstance(agents, list):
        raise ShapeError("missing sources, counts or agents")
    clean_counts = {}
    for key in COUNT_KEYS:
        number = counts.get(key)
        if isinstance(number, bool) or not isinstance(number, int) or number < 0:
            raise ShapeError("bad count")
        clean_counts[key] = min(number, MAX_COUNT)
    source, code = UNKNOWN_SOURCE, None
    cli = sources.get("cli")
    if isinstance(cli, dict):
        status = cli.get("status")
        source = status if isinstance(status, str) and status in SOURCE_STATUSES else UNKNOWN_SOURCE
        code = clean_text(cli.get("code"), CODE_MAX) or None
    rows = []
    for item in agents[:MAX_ROWS]:
        state = item.get("state") if isinstance(item, dict) else None
        if isinstance(state, str) and state in STATE_ORDER:
            rows.append((clean_text(item.get("alias"), ALIAS_MAX) or "Agent", state))
    rows.sort(key=lambda row: STATE_ORDER.index(row[1]))        # stable: the bridge's own order inside a state is kept
    return Snapshot(clean_counts, rows[:KEEP_AGENTS], source, code, clean_stamp(data.get("generatedAt")))

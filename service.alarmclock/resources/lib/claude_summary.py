"""What the TV is told about the Claude agents: a tiny, strictly checked summary (pure: no Kodi, no network).

The service publishes ONE window property (`ipc.PROP_CLAUDE_STATUS`) holding `to_json(summary)`; the display reads it back
through `parse` (via `ipc.read_claude_status`). Window properties are readable by every other add-on, so the summary is
deliberately small and carries nothing secret: no URL, no token, no agent id, no session text, only counts, short
cleaned aliases and fixed codes.

The JSON (compact, at most MAX_BYTES bytes of UTF-8, keys in this order):

    {"v":1,"s":"ok","c":[1,0,2,0,3,0],"a":[["Home Server","needs_you"],["Docs","working"]]}
    {"v":1,"s":"ok","c":[0,0,1,0,0,0],"a":[["Agent","working"]],"why":"degraded"}
    {"v":1,"s":"source","c":[0,0,0,0,0,0],"a":[],"why":"error","code":"command_timeout"}
    {"v":1,"s":"offline","c":[0,0,0,0,0,0],"a":[],"why":"unreachable","t":"2026-12-02T10:15"}

 * `v` is the format version (1). `s` is the one thing the display switches on:
     "ok"      fresh data. Show `c` and `a`. `why` is "degraded" when the bridge says "usable with caveats" (a hint, not an
               error).
     "source"  the bridge answered but its own data source has nothing usable (`why`: error | off | degraded | unknown;
               `code`: the bridge's failure code, e.g. command_timeout). An empty list here means "unknown", never "idle":
               show "Claude: unknown", not "no agents". `c` is all zeros and `a` empty.
     "offline" no usable answer for the whole stale window, or a problem only the user can fix. `why` is one of
               `bridge_model.REASONS` (unauthorized, misdirected_host, unreachable, timeout, ...; `bridge_model.explain` has a
               sentence for each). `t` is the minute of the last good answer (naive local time), when there was one. `c` is
               all zeros and `a` empty.
 * `c` counts the agents per state in the order of `COUNT_ORDER` (needs_you, failed, working, done, idle, stopped), each 0 to
   9999. `a` lists up to KEEP_AGENTS agents as [alias, state], most urgent first (COUNT_ORDER again); the list is cut from the
   end until the whole line fits, so `sum(c) - len(a)` agents are not named. An alias is 1 to 24 printable characters, no
   control or bracket characters (`bridge_model.clean_text`), so it can go into a label as it is.
 * No property at all means "nothing to show": the feature is off, or the display is not open.

The summary of a healthy bridge changes only when an agent changes state, so publishing it only on change (the poller does)
writes the property a few times an hour, not every poll.
"""
from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Any, List, NamedTuple, Optional, Tuple

from resources.lib import bridge_model
from resources.lib.bridge_model import ALIAS_MAX, CODE_MAX, KEEP_AGENTS, MAX_COUNT, Snapshot

VERSION = 1
MAX_BYTES = 512
OK, SOURCE, OFFLINE = "ok", "source", "offline"
STATUSES = (OK, SOURCE, OFFLINE)
COUNT_ORDER = bridge_model.STATE_ORDER
DEGRADED = "degraded"
ZEROS = (0,) * len(COUNT_ORDER)
SOURCE_WHY = ("error", "off", "degraded", "unknown")        # bridge_model.SOURCE_STATUSES plus UNKNOWN_SOURCE
_TOP_KEYS = frozenset(("v", "s", "c", "a", "why", "code", "t"))
_STAMP = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}")
_WORD = re.compile(r"[a-z][a-z_]{0,31}")


class Summary(NamedTuple):
    """The whole published state. A tuple, so two equal summaries compare equal (the poller publishes only on change)."""
    status: str
    counts: Tuple[int, ...] = ZEROS
    agents: Tuple[Tuple[str, str], ...] = ()
    why: Optional[str] = None
    code: Optional[str] = None
    last_ok: Optional[str] = None          # "YYYY-MM-DDTHH:MM", naive local time; only ever published with "offline"

    @property
    def total(self) -> int:
        return sum(self.counts)

    @property
    def unnamed(self) -> int:
        """How many agents are counted but not listed in `agents`."""
        return max(0, self.total - len(self.agents))

    def count(self, state: str) -> int:
        return self.counts[COUNT_ORDER.index(state)] if state in COUNT_ORDER else 0


def minute_stamp(moment: datetime) -> str:
    """A naive local time as published: `YYYY-MM-DDTHH:MM`."""
    return moment.strftime("%Y-%m-%dT%H:%M")


def for_snapshot(snapshot: Snapshot) -> Summary:
    """The summary of a bridge answer. Only a source that is `ok` (or `degraded` with agents counted) is shown as agents."""
    source = snapshot.source
    counts = tuple(snapshot.counts[name] for name in COUNT_ORDER)
    if source == "ok" or (source == "degraded" and sum(counts) > 0):
        return Summary(OK, counts, tuple(snapshot.agents[:KEEP_AGENTS]), DEGRADED if source == "degraded" else None)
    why = source if source in SOURCE_WHY else "unknown"
    code = bridge_model.clean_text(snapshot.source_code, CODE_MAX) or None
    return Summary(SOURCE, why=why, code=code)


def offline(reason: str, last_ok: Optional[str] = None) -> Summary:
    """No usable answer. `reason` is one of `bridge_model.REASONS`."""
    return Summary(OFFLINE, why=reason if reason in bridge_model.REASONS else bridge_model.BAD_RESPONSE,
                   last_ok=last_ok if isinstance(last_ok, str) and _STAMP.fullmatch(last_ok) else None)


def _document(summary: Summary, agents: Tuple[Tuple[str, str], ...]) -> str:
    out = {"v": VERSION, "s": summary.status, "c": list(summary.counts), "a": [list(row) for row in agents]}
    if summary.why:
        out["why"] = summary.why
    if summary.code:
        out["code"] = summary.code
    if summary.status == OFFLINE and summary.last_ok:
        out["t"] = summary.last_ok
    return json.dumps(out, separators=(",", ":"), ensure_ascii=False)


def to_json(summary: Summary) -> str:
    """The compact JSON of `summary`, at most MAX_BYTES bytes of UTF-8: agents are dropped from the end until it fits."""
    agents = tuple(summary.agents[:KEEP_AGENTS])
    text = _document(summary, agents)
    while len(text.encode("utf-8")) > MAX_BYTES and agents:
        agents = agents[:-1]
        text = _document(summary, agents)
    if len(text.encode("utf-8")) > MAX_BYTES:                    # cannot happen with checked fields; never publish too much
        text = _document(Summary(OFFLINE, why=bridge_model.BAD_RESPONSE), ())
    return text


def _count_list(value: Any) -> Optional[Tuple[int, ...]]:
    if not isinstance(value, list) or len(value) != len(COUNT_ORDER):
        return None
    for item in value:
        if isinstance(item, bool) or not isinstance(item, int) or not 0 <= item <= MAX_COUNT:
            return None
    return tuple(value)


def _agent_rows(value: Any) -> Optional[Tuple[Tuple[str, str], ...]]:
    if not isinstance(value, list) or len(value) > KEEP_AGENTS:
        return None
    rows: List[Tuple[str, str]] = []
    for item in value:
        if not isinstance(item, list) or len(item) != 2:
            return None
        alias, state = item
        if not isinstance(alias, str) or not isinstance(state, str) or state not in COUNT_ORDER:
            return None
        if not alias or len(alias) > ALIAS_MAX or bridge_model.clean_text(alias, ALIAS_MAX) != alias:
            return None
        rows.append((alias, state))
    return tuple(rows)


def parse(raw: Any) -> Optional[Summary]:
    """The summary in a property value, or None when it is not exactly what `to_json` writes: wrong type or size, bad JSON,
    unknown keys, a wrong version, a field of the wrong type or range, or text that is not clean. Never raises."""
    try:
        if not isinstance(raw, str) or not raw or len(raw.encode("utf-8")) > MAX_BYTES:
            return None
        data = json.loads(raw)
        if not isinstance(data, dict) or not _TOP_KEYS.issuperset(data) or not {"v", "s", "c", "a"} <= set(data):
            return None
        version = data["v"]
        if isinstance(version, bool) or version != VERSION or not isinstance(version, int):
            return None
        status = data["s"]
        counts, agents = _count_list(data["c"]), _agent_rows(data["a"])
        if status not in STATUSES or counts is None or agents is None:
            return None
        if status != OK and (counts != ZEROS or agents):
            return None                                           # only a healthy answer carries agents
        why, code, stamp = data.get("why"), data.get("code"), data.get("t")
        if why is not None and (not isinstance(why, str) or not _WORD.fullmatch(why)):
            return None
        if status == OK and why not in (None, DEGRADED):
            return None
        if status == SOURCE and why not in SOURCE_WHY:
            return None
        if status == OFFLINE and why not in bridge_model.REASONS:
            return None
        if "code" in data and (not isinstance(code, str) or not code or bridge_model.clean_text(code, CODE_MAX) != code):
            return None
        if code is not None and status != SOURCE:
            return None
        if "t" in data:
            if status != OFFLINE or not isinstance(stamp, str) or not _STAMP.fullmatch(stamp):
                return None
            datetime.strptime(stamp, "%Y-%m-%dT%H:%M")           # a real date and time
        return Summary(status, counts, agents, why, code, stamp)
    except (ValueError, TypeError, RecursionError, OverflowError):
        return None

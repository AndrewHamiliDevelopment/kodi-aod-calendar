#!/usr/bin/env python3
"""Run the real web server (REST API, uploads, static web UI) on this machine with no Kodi.

    ../.venv/bin/python tools/dev_server.py [--seed] [--host 127.0.0.1] [--port 8099] [--password dev]

Everything the device runs is real: `ApiServer`, `register_routes`, `register_upload_routes`, `ConfigStore`, `AlarmEngine`,
`Sounds`, `Media`. Only the Kodi side is fake: `FakeKodi` (tests/fakes.py) stands in for the player and a recording
`AodPort` stands in for the AOD window and an in-memory `MemorySettings` for the add-on settings (`/api/music`). Its calls (preview / open / close / config_changed) are printed and appended to
`aod-calls.log` in the temp data directory, whose path is printed at start. The data directory is deleted on exit.

`--seed` adds two sample alarms and one uploaded image. Port 0 picks a free port. Ctrl-C stops the server cleanly.

Calendar feeds: the real `CalendarPoller` runs (per-feed schedule, backoff, cache file `calendar_cache.json` in the data
directory, which is printed at start). Its network fetch is a STUB by default (`--calendar-fetch stub`), so QA needs no
internet: any feed URL answers with a generated calendar around today (a weekday stand-up, lunch, an appointment, an
all-day event and a multi-day trip, tagged with the host name). The host name picks the behaviour: `fail` in it answers
"HTTP 500", `notfound` answers "HTTP 404", `slow` takes 5 s (and can be aborted), `bad` answers "not an iCalendar feed";
every other host succeeds, and a repeated request with the ETag gets "not modified". `--calendar-fetch real` uses the
device's own fetcher (`ical_fetch.fetch`, real HTTP) instead. `GET /api/calendar/status` and the two refresh routes are
the real routes.
Claude status: `GET/PUT /api/claude-bridge` and `POST /api/claude-bridge/test` are the real routes (real validation, real merge
rules, 409/429 handling); only the poller behind them is a STUB (`FakeClaudePoller`, no network): it answers like the service
would, from the saved settings. The scenario is picked by the HOST NAME of the bridge address (a keyword in it), by the token
`wrong-token` (always "unauthorized"), or for the whole run by the environment variable `ALARMCLOCK_DEV_CLAUDE`
(`ALARMCLOCK_DEV_CLAUDE=timeout python tools/dev_server.py`). Any other host is a healthy bridge (1 needs you, 2+ working, 3 idle).
Keywords: unauthorized forbidden misdirected unreachable timeout tls redirect badresponse toolarge servererror ratelimited version
(failures, with the real fixed sentences), sourceerror sourceoff degraded empty idle (a bridge that answers but its own source is
down, degraded, or has no agents), slow (a check takes 2.5 s: try Check connection twice for the 409) and closed (the clock is
not open on the TV, so the poller waits). The token is never printed.
This file lives in tools/ and is not part of the add-on zip.
"""
from __future__ import annotations

import argparse
import io
import json
import os
import shutil
import signal
import struct
import sys
import tempfile
import threading
import time
import zlib
from datetime import date, datetime, timedelta
from typing import Any, Optional
from urllib.parse import urlsplit

ADDON_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ADDON_DIR)
sys.path.insert(0, os.path.join(ADDON_DIR, "tests"))     # tests/fakes.py (and its `resources` imports)

import xbmc  # noqa: E402  (the Kodistubs package: dev environment only)

from resources.lib import bridge_model, calendar_cache, ical_fetch  # noqa: E402
from resources.lib import config as config_module  # noqa: E402
from resources.lib.api import ApiDeps, register_routes  # noqa: E402
from resources.lib.api_uploads import register_upload_routes  # noqa: E402
from resources.lib.config import ConfigStore  # noqa: E402
from resources.lib.engine import AlarmEngine  # noqa: E402
from resources.lib.ical_poller import CalendarPoller  # noqa: E402
from resources.lib.media import Media  # noqa: E402
from resources.lib.playback import Playback  # noqa: E402
from resources.lib.server import ApiServer, Router  # noqa: E402
from resources.lib.sounds import Sounds  # noqa: E402
from fakes import FakeKodi, MemorySettings  # noqa: E402

WEB_ROOT = os.path.join(ADDON_DIR, "resources", "web")
BUILTIN_ROOT = os.path.join(ADDON_DIR, "resources", "media")
DEFAULT_SOUND = os.path.join(ADDON_DIR, "resources", "sounds", "default_alarm.wav")
_LEVELS = {getattr(xbmc, name, -1): name[3:] for name in ("LOGDEBUG", "LOGINFO", "LOGWARNING", "LOGERROR")}

_print_lock = threading.Lock()


def say(text: str) -> None:
    with _print_lock:
        print(text, flush=True)


class RecordingAod:
    """AodPort that only records: stdout plus a JSON-lines file, so a browser check can assert on the calls."""

    def __init__(self, log_path: str) -> None:
        self.log_path = log_path
        self.calls = []                                   # type: list
        self._lock = threading.Lock()

    def _record(self, name: str, detail: Optional[str] = None) -> None:
        entry = {"t": datetime.now().isoformat(timespec="milliseconds"), "call": name}
        if detail is not None:
            entry["detail"] = detail
        with self._lock:
            self.calls.append(entry)
            with open(self.log_path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry) + "\n")
        say("[aod] %s%s" % (name, " " + detail if detail else ""))

    def open(self) -> None:
        self._record("open")

    def close(self) -> None:
        self._record("close")

    def preview(self, aod_cfg: Optional[dict]) -> None:
        if aod_cfg is None:
            self._record("preview", "cleared")
        else:
            self._record("preview", "mode=%s digital=%s" % (aod_cfg.get("mode"), json.dumps(aod_cfg.get("digital"), sort_keys=True)))

    def config_changed(self) -> None:
        self._record("config_changed")


class LoggingUi:
    """UiPort that prints what the engine asks the TV to show."""

    def __getattr__(self, name: str):
        if name.startswith("_"):
            raise AttributeError(name)
        return lambda *args: say("[ui] %s %s" % (name, " ".join(str(a) for a in args)))


class MemoryTickStore:
    def __init__(self) -> None:
        self._when = None                                 # type: Optional[datetime]

    def load(self) -> Optional[datetime]:
        return self._when

    def save(self, when: datetime) -> None:
        self._when = when


def sample_png(width: int = 640, height: int = 360) -> bytes:
    """A small gradient PNG, made with the standard library only."""
    rows = bytearray()
    for y in range(height):
        rows.append(0)
        for x in range(width):
            rows += bytes((40 + 180 * x // width, 60 + 120 * y // height, 140 + 60 * (x + y) // (width + height)))
    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes(rows), 9)) + chunk(b"IEND", b""))


def seed(store: ConfigStore, media: Media) -> None:
    soon = date.today() + timedelta(days=3)
    store.update(lambda cfg: cfg["alarms"].extend([
        config_module.new_alarm(label="Weekday wake-up", time="06:30", days=[1, 2, 3, 4, 5]),
        config_module.new_alarm(label="Dentist (one time)", time="08:15", days=[], one_shot_date=soon.isoformat(),
                                snooze_minutes=5),
    ]))
    data = sample_png()
    media.save("sample.png", io.BytesIO(data), len(data), "Sample image")


def stub_calendar_text(url: str) -> str:
    """A small calendar around today for any feed URL: the host name (never the path or query) tags the titles."""
    host = (urlsplit(url).hostname or "feed").split(".")[0][:20]
    today = date.today()

    def day(offset: int, hhmm: str = "") -> str:
        text = (today + timedelta(days=offset)).strftime("%Y%m%d")
        return text + ("T" + hhmm + "00" if hhmm else "")

    def event(uid, title, start, end, extra="", value=""):
        return ("BEGIN:VEVENT\r\nUID:%s-%s@stub\r\nSUMMARY:%s (%s)\r\nDTSTART%s:%s\r\nDTEND%s:%s\r\n%sEND:VEVENT\r\n"
                % (host, uid, title, host, value, start, value, end, extra))

    body = [
        event("standup", "Stand-up", day(-3, "0930"), day(-3, "0945"), "RRULE:FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR\r\n"),
        event("lunch", "Lunch", day(0, "1200"), day(0, "1300")),
        event("dentist", "Dentist", day(2, "1500"), day(2, "1600")),
        event("late", "Late call", day(0, "2100"), day(0, "2230")),
        event("holiday", "Holiday", day(3), day(4), value=";VALUE=DATE"),
        event("trip", "Trip", day(5), day(9), value=";VALUE=DATE"),
        event("monthly", "Monthly review", day(-20, "1400"), day(-20, "1500"), "RRULE:FREQ=MONTHLY\r\n"),
    ]
    return "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//alarmclock dev stub//EN\r\n" + "".join(body) + "END:VCALENDAR\r\n"


def stub_fetch(url, etag=None, last_modified=None, should_abort=None):
    """Stands in for `ical_fetch.fetch` in the dev server (see the module docstring for the host-name behaviours)."""
    host = (urlsplit(url).hostname or "").lower()
    say("[calendar] stub fetch of %s" % ical_fetch.mask_url(url))
    if "fail" in host:
        return ical_fetch.FetchResult.failed("HTTP 500")
    if "notfound" in host:
        return ical_fetch.FetchResult.failed("HTTP 404")
    if "bad" in host:
        return ical_fetch.FetchResult.failed("not an iCalendar feed")
    if "slow" in host:
        end = time.monotonic() + 5.0
        while time.monotonic() < end:
            if should_abort is not None and should_abort():
                return ical_fetch.FetchResult.failed("aborted")
            time.sleep(0.05)
    if etag == "stub-1":
        return ical_fetch.FetchResult(ical_fetch.NOT_MODIFIED, etag=etag)
    return ical_fetch.FetchResult(ical_fetch.OK, stub_calendar_text(url), etag="stub-1")


# --- the Claude status poller stub ---------------------------------------------------------------------------------------

CLAUDE_ENV = "ALARMCLOCK_DEV_CLAUDE"
CLAUDE_FAILURES = {                       # scenario keyword -> (reason code, HTTP status or None)
    "unauthorized": (bridge_model.UNAUTHORIZED, 401),
    "forbidden": (bridge_model.FORBIDDEN, 403),
    "misdirected": (bridge_model.MISDIRECTED_HOST, 421),
    "unreachable": (bridge_model.UNREACHABLE, None),
    "timeout": (bridge_model.TIMEOUT, None),
    "tls": (bridge_model.TLS_ERROR, None),
    "redirect": (bridge_model.REDIRECT_REFUSED, 302),
    "badresponse": (bridge_model.BAD_RESPONSE, 200),
    "toolarge": (bridge_model.TOO_LARGE, 200),
    "servererror": (bridge_model.SERVER_ERROR, 500),
    "ratelimited": (bridge_model.RATE_LIMITED, 429),
    "version": (bridge_model.UNSUPPORTED_VERSION, 200),
}
CLAUDE_TWISTS = ("sourceerror", "sourceoff", "degraded", "empty", "idle")      # the bridge answers, with a twist
CLAUDE_SCENARIOS = tuple(CLAUDE_FAILURES) + CLAUDE_TWISTS + ("slow", "closed", "ok")
CLAUDE_WRONG_TOKEN = "wrong-token"
_ZERO_COUNTS = {"working": 0, "needs_you": 0, "idle": 0, "done": 0, "failed": 0, "stopped": 0}


def claude_scenario(url: str, token: str, forced: str = "") -> str:
    """The behaviour of the stub bridge for this address and token (see the module docstring)."""
    if forced in CLAUDE_SCENARIOS:
        return forced
    if token == CLAUDE_WRONG_TOKEN:
        return "unauthorized"
    host = (urlsplit(url).hostname or "").lower()
    return next((name for name in CLAUDE_SCENARIOS if name != "ok" and name in host), "ok")


def claude_counts(scenario: str, now: float) -> dict:
    """The agent counts of the stub bridge; `working` moves every 15 s so that a refresh of the page visibly changes."""
    if scenario in ("empty", "sourceerror", "sourceoff"):
        return dict(_ZERO_COUNTS)
    if scenario == "idle":
        return dict(_ZERO_COUNTS, idle=3)
    return dict(_ZERO_COUNTS, needs_you=1, working=2 + int(now // 15) % 3, idle=3)


def claude_answer(scenario: str, now: float) -> dict:
    """What one fetch of the stub bridge gives: ok, reason, http_status, source, source_code, counts."""
    if scenario in CLAUDE_FAILURES:
        reason, http = CLAUDE_FAILURES[scenario]
        return {"ok": False, "reason": reason, "http_status": http, "source": None, "source_code": None, "counts": None}
    source, code = "ok", None
    if scenario == "sourceerror":
        source, code = "error", "command_timeout"
    elif scenario == "sourceoff":
        source = "off"
    elif scenario == "degraded":
        source, code = "degraded", "slow_source"
    return {"ok": True, "reason": None, "http_status": 200, "source": source, "source_code": code,
            "counts": claude_counts(scenario, now)}


class FakeClaudePoller:
    """Stands in for the Claude status poller (`api.ClaudePort`: status / test / config_changed) with no network and no thread.

    It looks at the saved `claude_bridge` section like the service does (off, needs setup, waiting while the clock is closed,
    active) and "asks" the stub bridge when the settings change and then every `poll_seconds` while active, whenever the status
    is read. The token is only compared with the magic `wrong-token`: it is never kept here, printed or returned."""

    def __init__(self, store: ConfigStore, clock=time.time, forced: str = "") -> None:
        self._store = store
        self._clock = clock
        self._forced = forced if forced in CLAUDE_SCENARIOS else ""
        self._lock = threading.Lock()
        self._reset()
        if forced and not self._forced:
            say("[claude] %s=%r is not a scenario; use one of: %s" % (CLAUDE_ENV, forced, " ".join(CLAUDE_SCENARIOS)))

    def _reset(self) -> None:
        self._asked_at = None                              # type: Optional[float]
        self._good_at = None                               # type: Optional[float]
        self._answer = None                                # type: Optional[dict]
        self._counts = None                                # type: Optional[dict]
        self._source, self._source_code = "unknown", None  # of the last good answer

    def config_changed(self) -> None:
        with self._lock:
            self._asked_at = None                          # the next read of the status asks the bridge again, at once

    def _ask(self, cfg: dict, now: float, scenario: str) -> None:
        self._answer = claude_answer(scenario, now)
        self._asked_at = now
        if self._answer["ok"]:
            self._good_at, self._source, self._source_code = now, self._answer["source"], self._answer["source_code"]
        if self._answer["counts"] is not None:
            self._counts = self._answer["counts"]
        say("[claude] asked %s: %s" % (urlsplit(cfg["url"]).netloc, self._answer["reason"] or "answered"))

    @staticmethod
    def _iso(when: Optional[float]) -> Optional[str]:
        return None if when is None else datetime.fromtimestamp(when).replace(microsecond=0).isoformat()

    def status(self) -> dict:
        with self._lock:
            cfg, now = self._store.get()["claude_bridge"], self._clock()
            scenario = claude_scenario(cfg["url"], cfg["token"], self._forced)
            if not cfg["enabled"]:
                polling = "off"
            elif not (cfg["url"] and cfg["token"]):
                polling = "needs_setup"
            else:
                polling = "waiting" if scenario == "closed" else "active"
            if polling in ("off", "needs_setup"):
                self._reset()
            elif self._asked_at is None or (polling == "active" and now - self._asked_at >= cfg["poll_seconds"]):
                self._ask(cfg, now, scenario)
            answer = self._answer
            failed = answer is not None and not answer["ok"]
            reason = answer["reason"] if failed else (bridge_model.INVALID_CONFIG if polling == "needs_setup" else None)
            stale = self._good_at is not None and now - self._good_at > cfg["stale_after_seconds"]
            if answer is None:
                shown = None
            elif failed:
                shown = "offline" if (reason in bridge_model.CONFIG_REASONS or self._good_at is None or stale) else "ok"
            else:
                shown = "source" if answer["source"] in ("off", "error", "unknown") else "ok"
            result = None if answer is None else "error" if failed else "source" if shown == "source" else "ok"
            return {
                "polling": polling, "display_open": polling == "active", "fetching": False,
                "result": result, "reason": reason, "message": bridge_model.explain(reason, cfg["url"]) if reason else None,
                "http_status": answer["http_status"] if answer else None,
                "last_ok": self._iso(self._good_at), "last_attempt": self._iso(self._asked_at), "stale": stale,
                "source": self._source, "source_code": self._source_code,
                "counts": dict(self._counts) if self._counts is not None else None, "shows": shown,
            }

    def test(self, url: str, token: str) -> dict:
        scenario = claude_scenario(url, token, self._forced)
        started = time.monotonic()
        if scenario == "slow":
            time.sleep(2.5)
        answer = claude_answer(scenario, self._clock())
        reason = answer["reason"]
        elapsed = int((time.monotonic() - started) * 1000) if scenario == "slow" else (3000 if reason == "timeout" else 38)
        say("[claude] checked %s: %s" % (urlsplit(url).netloc, reason or "answered"))
        return {"ok": answer["ok"], "reason": reason, "message": bridge_model.explain(reason, url) if reason else None,
                "http_status": answer["http_status"], "source": answer["source"], "source_code": answer["source_code"],
                "counts": answer["counts"], "elapsed_ms": elapsed}


def build(args: argparse.Namespace, data_dir: str):
    store = ConfigStore(os.path.join(data_dir, "config.json"))
    store.load()
    sounds = Sounds(data_dir, DEFAULT_SOUND)
    media = Media(data_dir)
    if args.seed:
        seed(store, media)
    kodi = FakeKodi()
    playback = Playback(kodi)
    aod = RecordingAod(os.path.join(data_dir, "aod-calls.log"))

    def disable_one_shot(alarm_id: str) -> None:
        def mutate(cfg: dict) -> None:
            for alarm in cfg["alarms"]:
                if alarm.get("id") == alarm_id:
                    alarm["enabled"] = False
        store.update(mutate)

    engine = AlarmEngine(store.get, playback, LoggingUi(), sounds.resolve, DEFAULT_SOUND, MemoryTickStore(),
                         disable_one_shot)
    fetch = ical_fetch.fetch if getattr(args, "calendar_fetch", "stub") == "real" else stub_fetch
    calendar = CalendarPoller(lambda: store.get()["aod"]["calendar"]["feeds"], calendar_cache.cache_path(data_dir),
                              fetch=fetch)
    router = Router()
    claude = FakeClaudePoller(store, forced=os.environ.get(CLAUDE_ENV, "").strip().lower())
    # the add-on settings (music options) live in memory: the same defaults as settings.xml, lost on exit
    register_routes(router, ApiDeps(store, engine, aod, playback.reader(), settings=MemorySettings(), calendar=calendar,
                                    claude=claude))
    register_upload_routes(router, sounds, media)
    server = ApiServer(host=args.host, port=args.port, password=args.password, web_root=WEB_ROOT,
                       builtin_root=BUILTIN_ROOT, router=router)
    server.calendar_poller = calendar           # main() starts and stops it
    return server, engine, aod


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Run the alarm clock web UI against a fake Kodi.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8099, help="0 picks a free port")
    parser.add_argument("--password", default="dev")
    parser.add_argument("--seed", action="store_true", help="add two sample alarms and one uploaded image")
    parser.add_argument("--calendar-fetch", choices=("stub", "real"), default="stub",
                        help="stub: generated calendars, no network (default); real: fetch the feed URLs over HTTP")
    args = parser.parse_args(argv)

    signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))   # same clean exit as Ctrl-C
    xbmc.log = lambda msg, level=0: say("[log %s] %s" % (_LEVELS.get(level, level), msg))
    data_dir = tempfile.mkdtemp(prefix="alarmclock-dev-")
    stop = threading.Event()
    ticker = None                                          # type: Optional[threading.Thread]
    server = None
    try:
        server, engine, aod = build(args, data_dir)
        server.start()
        server.calendar_poller.start()

        def tick_loop() -> None:
            while not stop.wait(1.0):
                engine.tick()

        ticker = threading.Thread(target=tick_loop, name="dev-engine-tick", daemon=True)
        ticker.start()
        shown = "127.0.0.1" if args.host in ("0.0.0.0", "::") else args.host
        say("Alarm clock web UI:  http://%s:%d/   (password: %s)" % (shown, server.port, args.password))
        say("Data directory:      %s   (deleted on exit)" % data_dir)
        say("Display calls log:   %s" % aod.log_path)
        say("Calendar cache:      %s   (%s fetch)" % (calendar_cache.cache_path(data_dir), args.calendar_fetch))
        say("Press Ctrl-C to stop.")
        while not stop.wait(0.5):
            pass
    except KeyboardInterrupt:
        say("Stopping...")
    finally:
        stop.set()
        if server is not None:
            if getattr(server, "calendar_poller", None) is not None:
                server.calendar_poller.stop()
            server.stop()
        if ticker is not None:
            ticker.join(3)
        shutil.rmtree(data_dir, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())

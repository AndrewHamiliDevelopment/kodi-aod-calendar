"""Keeps the calendar event cache up to date: one scheduler thread, a per-feed schedule, one short-lived worker per fetch.

Who does what
 * `CalendarPoller.step()` is the whole scheduling logic and runs on the scheduler thread (`start()`); tests call it
   directly with an injected clock, fetch function and `spawn`. It reconciles the feed list with the config (a feed
   that is added or enabled is fetched at once, one that is removed or disabled is dropped with its events, a feed
   whose URL changed starts over, one whose interval changed is rescheduled alone), starts a worker for every feed
   that is due, and writes the cache file when something changed.
 * A worker fetches and parses ONE feed (`ical_fetch.fetch`, `ical.parse_ics`) and hands the result back. A slow or
   failing feed therefore only delays itself; the scheduler never waits for a fetch.
 * A feed that fails is retried after 60 s, 120 s, 240 s ... never later than its own poll interval, and keeps its last
   good events meanwhile. A 304 (not modified) counts as a success.
 * A manual refresh only makes a feed due now (at least MIN_REFRESH_GAP seconds after its previous fetch).
 * After every step the poller summarizes the freshness for the TV ("Updated 09:29") and hands it to the injected
   `publish(last_ok, failing)` callback, only when it changed: `last_ok` is the newest successful poll (a 304 and an
   unchanged result count) across the enabled feeds, `failing` how many enabled feeds failed their latest attempt. The
   cache file rewrites its stamps only hourly (TOUCH_SECONDS), so this callback is the live path. It is never called
   with the lock held, and a callback that raises is logged once and tried again on the next step.

Time: due times are monotonic seconds (`mono`); stamps shown to people (`last_ok`, `next_poll`, `generated_at`) are naive
device-local ISO strings from `wall`.

Logging: only the feed's name and `scheme://host` (`ical_fetch.mask_url`) are ever logged, each distinct problem once
until the feed recovers. The thread is a daemon and `stop()` joins it for a bounded time; workers are daemons that check
an abort flag between chunks, so Kodi never waits for a slow feed on exit.
"""
from __future__ import annotations

import hashlib
import threading
import time
import traceback
from datetime import datetime, timedelta, tzinfo
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from resources.lib import calendar_cache, ical, ical_fetch, log

BACKOFF_BASE = 60.0             # seconds after the first failure; doubles for every further one
MIN_REFRESH_GAP = 10.0          # a manual refresh never starts a fetch sooner than this after the previous one
MAX_WAIT = 3600.0              # the scheduler wakes at least this often (config changes and results wake it sooner)
TOUCH_SECONDS = 3600.0          # `last_ok` only changed -> the cache file is rewritten at most this often
STOP_JOIN_SECONDS = 2.0
MAX_ERROR_CHARS = 80

FeedConfig = Dict[str, Any]
Spawn = Callable[[Callable[[], None]], None]


def backoff_delay(failures: int, interval_seconds: float) -> float:
    """Seconds until the next try: the poll interval after a success, else 60 * 2^(failures-1) capped at the interval."""
    if failures <= 0:
        return interval_seconds
    return min(interval_seconds, BACKOFF_BASE * (2 ** min(failures - 1, 30)))


class _Feed:
    """What the poller knows about one enabled feed."""

    def __init__(self, cfg: FeedConfig, now: float) -> None:
        self.id = cfg["id"]
        self.name = cfg["name"]
        self.url = cfg["url"]
        self.color = cfg["color"]
        self.poll_minutes = cfg["poll_minutes"]
        self.gen = 0                                # bumped when the URL changes: a late result is then discarded
        self.next_due = now                         # monotonic seconds; None while a fetch is running
        self.in_flight = False
        self.failures = 0
        self.last_attempt = None                    # type: Optional[float]   # when the last fetch ended
        self.etag = None                            # type: Optional[str]
        self.last_modified = None                   # type: Optional[str]
        self.last_ok = None                         # type: Optional[str]
        self.last_error = None                      # type: Optional[str]
        self.events = []                            # type: List[Dict[str, Any]]
        self.body_hash = None                       # type: Optional[str]
        self.body_day = None                        # type: Optional[str]
        self.logged_error = None                    # type: Optional[str]
        self.logged_warnings = set()                # type: Set[str]
        self.logged_count = None                    # type: Optional[int]

    @property
    def interval(self) -> float:
        return self.poll_minutes * 60.0


class CalendarPoller:
    def __init__(self, get_feeds: Callable[[], List[FeedConfig]], cache_path: str,
                 fetch: Callable[..., "ical_fetch.FetchResult"] = ical_fetch.fetch,
                 mono: Callable[[], float] = time.monotonic,
                 wall: Callable[[], datetime] = datetime.now,
                 local_tz: Optional[tzinfo] = None,
                 spawn: Optional[Spawn] = None,
                 publish: Optional[Callable[[Optional[str], int], None]] = None) -> None:
        self._get_feeds = get_feeds
        self._cache_path = cache_path
        self._fetch = fetch
        self._mono = mono
        self._wall = wall
        self._local_tz = local_tz
        self._spawn = spawn if spawn is not None else self._spawn_thread
        self._publish = publish if publish is not None else (lambda last_ok, failing: None)
        self._published = None              # type: Optional[Tuple[Optional[str], int]]   # what the callback last accepted
        self._publish_failing = False
        self._cond = threading.Condition(threading.Lock())     # guards everything below
        self._cache_lock = threading.Lock()                    # one cache write at a time
        self._feeds = {}                    # type: Dict[str, _Feed]
        self._order = []                    # type: List[str]    # feed ids in config order
        self._restored = {}                 # type: Dict[str, Dict[str, Any]]
        self._config_dirty = True
        self._cache_version = 0             # raised whenever the cache content changed ...
        self._written_version = 0           # ... and copied here once that version is in the file
        self._touch_pending = False
        self._last_write = None             # type: Optional[float]
        self._write_failing = False
        self._first_reconcile = True
        self._wake = False
        self._stop = threading.Event()
        self._thread = None                 # type: Optional[threading.Thread]

    # -- lifecycle ---------------------------------------------------------------------------------------------

    def start(self) -> None:
        """Load the last cache (so the display has data before any fetch) and start the scheduler thread. Never raises."""
        try:
            if self._thread is not None:
                return
            thread = threading.Thread(target=self._run, name="alarmclock-calendar", daemon=True)
            self._thread = thread
            thread.start()
        except Exception:  # noqa: BLE001
            log.error("cannot start the calendar poller: %s", traceback.format_exc())

    def stop(self, timeout: float = STOP_JOIN_SECONDS) -> None:
        """Stop the scheduler and tell running fetches to give up; waits at most `timeout` seconds. Never raises."""
        try:
            self._stop.set()
            with self._cond:
                self._cond.notify_all()
            thread = self._thread
            if thread is not None and thread is not threading.current_thread():
                thread.join(timeout)
                if thread.is_alive():
                    log.warning("the calendar poller did not stop within %.1f seconds: carrying on", timeout)
        except Exception:  # noqa: BLE001
            log.error("cannot stop the calendar poller: %s", traceback.format_exc())

    # -- calls from other threads (never block on I/O) ------------------------------------------------------------

    def config_changed(self) -> None:
        """The config may have changed: the scheduler re-reads the feed list on its next step."""
        with self._cond:
            self._config_dirty = True
            self._wake = True
            self._cond.notify_all()

    def refresh(self, feed_id: Optional[str] = None) -> List[str]:
        """Make one feed (or all) due now. Returns the ids that were queued: a feed that is already being fetched, is
        unknown or is disabled is not in the list."""
        self._reconcile_now()
        queued = []         # type: List[str]
        with self._cond:
            now = self._mono()
            for fid in ([feed_id] if feed_id is not None else list(self._order)):
                feed = self._feeds.get(fid)
                if feed is None or feed.in_flight:
                    continue
                earliest = now if feed.last_attempt is None else max(now, feed.last_attempt + MIN_REFRESH_GAP)
                feed.next_due = earliest
                queued.append(fid)
            self._wake = True
            self._cond.notify_all()
        return queued

    def status(self) -> List[Dict[str, Any]]:
        """One entry per configured feed (enabled or not), in config order, for GET /api/calendar/status."""
        feeds = self._read_config()
        with self._cond:
            now, wall = self._mono(), self._wall()
            out = []        # type: List[Dict[str, Any]]
            for cfg in feeds or []:
                feed = self._feeds.get(cfg["id"]) if cfg.get("enabled") else None
                next_poll = None
                if feed is not None and not feed.in_flight and feed.next_due is not None:
                    next_poll = _iso(wall + timedelta(seconds=max(0.0, feed.next_due - now)))
                out.append({"id": cfg["id"], "name": cfg["name"], "color": cfg["color"], "enabled": bool(cfg["enabled"]),
                            "poll_minutes": cfg["poll_minutes"],
                            "last_ok": feed.last_ok if feed else None,
                            "last_error": feed.last_error if feed else None,
                            "event_count": len(feed.events) if feed else 0,
                            "next_poll": next_poll,
                            "fetching": bool(feed and feed.in_flight)})
            return out

    # -- the scheduler ------------------------------------------------------------------------------------------------

    def _run(self) -> None:
        self.load_cache()                   # off the caller's thread: the display has data before the first fetch ends
        while not self._stop.is_set():
            try:
                wait = self.step()
            except Exception:  # noqa: BLE001  (a bug must not end the thread)
                log.error("calendar poller step failed: %s", traceback.format_exc())
                wait = MAX_WAIT
            with self._cond:
                if not self._stop.is_set() and not self._wake:
                    self._cond.wait(wait)
                self._wake = False

    def step(self) -> float:
        """One scheduling pass: reconcile with the config, start the fetches that are due, write the cache if it
        changed. Returns how long to sleep (seconds). Public so tests can drive it with a fake clock."""
        feeds = None        # type: Optional[List[FeedConfig]]
        if self._take_config_dirty():
            feeds = self._read_config()
            if feeds is None:               # unreadable: look again on the next pass
                with self._cond:
                    self._config_dirty = True
        todo = []           # type: List[Tuple[str, Callable[[], None]]]
        with self._cond:
            now = self._mono()
            if feeds is not None:
                self._reconcile(feeds, now)
            for fid in self._order:
                feed = self._feeds[fid]
                if not feed.in_flight and feed.next_due is not None and feed.next_due <= now:
                    feed.in_flight = True
                    feed.next_due = None
                    todo.append((fid, self._job(feed)))
        for fid, job in todo:
            try:
                self._spawn(job)
            except Exception:  # noqa: BLE001  (no thread could be started: try again later)
                log.error("cannot start a calendar fetch: %s", traceback.format_exc())
                with self._cond:
                    feed = self._feeds.get(fid)
                    if feed is not None:
                        feed.in_flight, feed.next_due = False, self._mono() + BACKOFF_BASE
        with self._cond:                    # after the spawns: a worker that was quick is already in this document
            now = self._mono()
            document, version = self._cache_document(now)
            waits = [f.next_due - now for f in self._feeds.values() if f.next_due is not None and not f.in_flight]
            wait = min([MAX_WAIT] + [max(0.05, w) for w in waits])
            if self._touch_pending and self._last_write is not None:
                wait = min(wait, max(0.05, self._last_write + TOUCH_SECONDS - now))
            summary = self._summary()
        if document is not None:
            self._write(document, version, now)
        self._publish_summary(summary)
        return wait

    def _summary(self) -> Tuple[Optional[str], int]:
        """(newest `last_ok` of the enabled feeds, how many of them failed their latest attempt), lock held. The feed
        table holds enabled feeds only. A feed that never succeeded and failed counts as failing; a stamp that is not a
        naive ISO time (a hand-edited cache) is ignored."""
        stamps = [f.last_ok for f in self._feeds.values() if _naive_iso(f.last_ok)]
        failing = sum(1 for f in self._feeds.values() if f.last_error is not None)
        return (max(stamps) if stamps else None), failing

    def _publish_summary(self, summary: Tuple[Optional[str], int]) -> None:
        """Hand the summary to the callback when it differs from the one it last accepted. Never raises."""
        if summary == self._published:
            return
        try:
            self._publish(*summary)
        except Exception:  # noqa: BLE001  (a broken sink must not stop the scheduler; it is tried again next step)
            if not self._publish_failing:
                self._publish_failing = True
                log.error("cannot publish the calendar update stamp: %s", traceback.format_exc())
            return
        self._publish_failing = False
        self._published = summary

    def _take_config_dirty(self) -> bool:
        with self._cond:
            dirty, self._config_dirty = self._config_dirty, False
            return dirty

    def _read_config(self) -> Optional[List[FeedConfig]]:
        try:
            feeds = self._get_feeds()
            return [f for f in feeds if isinstance(f, dict) and isinstance(f.get("id"), str)]
        except Exception:  # noqa: BLE001
            log.error("cannot read the calendar feeds from the config: %s", traceback.format_exc())
            return None

    def _reconcile_now(self) -> None:
        """Bring the feed table up to date with the config right now (for `refresh`, which must know a feed that
        was only just added)."""
        feeds = self._read_config()
        if feeds is None:
            return
        with self._cond:
            self._config_dirty = False
            self._reconcile(feeds, self._mono())

    def _reconcile(self, feeds: List[FeedConfig], now: float) -> None:
        """Make the feed table match the config (lock held)."""
        wanted = [f for f in feeds if f.get("enabled")]
        ids = [f["id"] for f in wanted]
        changed = self._first_reconcile
        self._first_reconcile = False
        for fid in [i for i in self._feeds if i not in ids]:
            feed = self._feeds.pop(fid)
            log.info("calendar feed %r removed or disabled", feed.name)
            changed = True
        for cfg in wanted:
            feed = self._feeds.get(cfg["id"])
            if feed is None:
                feed = _Feed(cfg, now)
                self._feeds[cfg["id"]] = feed
                self._restore(feed)
                changed = True
                continue
            if feed.url != cfg["url"]:
                feed.url, feed.gen = cfg["url"], feed.gen + 1
                feed.events, feed.etag, feed.last_modified, feed.body_hash = [], None, None, None
                feed.last_ok = feed.last_error = None
                feed.failures, feed.in_flight, feed.next_due = 0, False, now
                feed.logged_error, feed.logged_count = None, None
                changed = True
            if feed.name != cfg["name"] or feed.color != cfg["color"]:
                feed.name, feed.color = cfg["name"], cfg["color"]
                changed = True
            if feed.poll_minutes != cfg["poll_minutes"]:
                feed.poll_minutes = cfg["poll_minutes"]
                if not feed.in_flight:
                    feed.next_due = self._next_due(feed, now)
        self._order = ids
        if changed:
            self._cache_version += 1
        self._wake = True
        self._cond.notify_all()

    @staticmethod
    def _next_due(feed: _Feed, now: float) -> float:
        """Due time after the interval changed: counted from the end of the last fetch, never in the past."""
        if feed.last_attempt is None:
            return now
        return max(now, feed.last_attempt + backoff_delay(feed.failures, feed.interval))

    # -- fetching ---------------------------------------------------------------------------------------------------------

    @staticmethod
    def _spawn_thread(job: Callable[[], None]) -> None:
        thread = threading.Thread(target=job, name="alarmclock-ical-fetch", daemon=True)
        thread.start()

    def _job(self, feed: _Feed) -> Callable[[], None]:
        fid, gen, url, etag, modified = feed.id, feed.gen, feed.url, feed.etag, feed.last_modified

        def run() -> None:
            self._work(fid, gen, url, etag, modified)
        return run

    def _gone(self, fid: str, gen: int) -> bool:
        feed = self._feeds.get(fid)
        return feed is None or feed.gen != gen

    def _work(self, fid: str, gen: int, url: str, etag: Optional[str], modified: Optional[str]) -> None:
        """Fetch and parse one feed (a worker thread, or inline in tests). Never raises."""
        try:
            abort = lambda: self._stop.is_set() or self._gone(fid, gen)  # noqa: E731
            try:
                result = self._fetch(url, etag, modified, abort)
            except Exception as exc:  # noqa: BLE001  (a fetch function must not raise, but a bug must not hang the feed)
                result = ical_fetch.FetchResult.failed("unexpected error (%s)" % type(exc).__name__)
            events, warnings = None, []     # type: Optional[List[Dict[str, Any]]], List[str]
            digest = day = None
            if result.status == ical_fetch.OK:
                today = self._wall().date()
                digest, day = hashlib.sha1(result.text.encode("utf-8", "replace")).hexdigest(), today.isoformat()
                with self._cond:
                    known = self._feeds.get(fid)
                    same = known is not None and known.gen == gen and known.body_hash == digest and known.body_day == day
                if not same:
                    parsed = ical.parse_ics(result.text, today, self._local_tz)
                    events, warnings = parsed.events, parsed.warnings
                    if parsed.skipped:
                        warnings = warnings + ["%d malformed events skipped" % parsed.skipped]
            if self._stop.is_set():
                return                                  # shutting down: no result, no log line
            self._finish(fid, gen, result, events, warnings, digest, day)
        except Exception:  # noqa: BLE001
            log.error("calendar fetch worker failed: %s", traceback.format_exc())
            with self._cond:
                feed = self._feeds.get(fid)
                if feed is not None and feed.gen == gen:
                    feed.in_flight = False
                    feed.next_due = self._mono() + BACKOFF_BASE
                self._wake = True
                self._cond.notify_all()

    def _finish(self, fid: str, gen: int, result: "ical_fetch.FetchResult", events: Optional[List[Dict[str, Any]]],
                warnings: List[str], digest: Optional[str], day: Optional[str]) -> None:
        notes = []          # type: List[Tuple[Callable[..., None], tuple]]
        with self._cond:
            feed = self._feeds.get(fid)
            if feed is None or feed.gen != gen:
                return                                  # removed, disabled or re-pointed while it was running
            now = self._mono()
            stamp = _iso(self._wall())
            feed.in_flight = False
            feed.last_attempt = now
            masked = ical_fetch.mask_url(feed.url)
            if result.status == ical_fetch.ERROR:
                feed.failures += 1
                error = _short(result.error or "fetch failed", feed.url)
                if error != feed.last_error:
                    self._cache_version += 1
                feed.last_error = error
                if feed.logged_error != error:
                    feed.logged_error = error
                    notes.append((log.warning, ("calendar feed %r (%s): %s; keeping the last events, retrying",
                                                feed.name, masked, error)))
            else:
                recovered = feed.logged_error is not None
                feed.failures = 0
                feed.last_ok = stamp
                if feed.last_error is not None:
                    self._cache_version += 1
                feed.last_error = feed.logged_error = None
                if result.status == ical_fetch.OK:
                    feed.etag, feed.last_modified = result.etag, result.last_modified
                    if events is not None:
                        feed.body_hash, feed.body_day = digest, day
                        if events != feed.events:
                            feed.events = events
                            self._cache_version += 1
                        else:
                            self._touch_pending = True
                    else:
                        self._touch_pending = True
                    for warning in warnings:
                        if warning not in feed.logged_warnings and len(feed.logged_warnings) < 20:
                            feed.logged_warnings.add(warning)
                            notes.append((log.warning, ("calendar feed %r (%s): %s", feed.name, masked, warning)))
                    if recovered or feed.logged_count != len(feed.events):
                        feed.logged_count = len(feed.events)
                        notes.append((log.info, ("calendar feed %r (%s): %d events in the window%s", feed.name, masked,
                                                 len(feed.events), " (recovered)" if recovered else "")))
                else:                                   # not modified
                    self._touch_pending = True
                    if recovered:
                        notes.append((log.info, ("calendar feed %r (%s): reachable again", feed.name, masked)))
            feed.next_due = now + backoff_delay(feed.failures, feed.interval)
            self._wake = True
            self._cond.notify_all()
        for emit, args in notes:
            emit(*args)

    # -- the cache file -------------------------------------------------------------------------------------------------------

    def _restore(self, feed: _Feed) -> None:
        """Give a feed that is new to this process the events the last run left in the cache file (lock held)."""
        saved = self._restored.pop(feed.id, None)
        if saved is not None:
            feed.events = saved["events"]
            feed.last_ok = saved["last_ok"]
            feed.last_error = saved["last_error"]

    def load_cache(self) -> None:
        """Adopt the events the last run left in the cache file, for feeds that are still configured."""
        cache = calendar_cache.read_cache(self._cache_path)
        if cache is None:
            return
        by_feed = {}        # type: Dict[str, List[Dict[str, Any]]]
        for event in cache["events"]:
            by_feed.setdefault(event["feed_id"], []).append(
                {"title": event["title"], "start": event["start"], "end": event["end"], "all_day": event["all_day"]})
        with self._cond:
            for feed in cache["feeds"]:
                self._restored[feed["id"]] = {"events": by_feed.get(feed["id"], []), "last_ok": feed["last_ok"],
                                              "last_error": feed["last_error"]}

    def _cache_document(self, now: float) -> Tuple[Optional[Dict[str, Any]], int]:
        """(the document to write, its version), or (None, 0) when the file is up to date (lock held)."""
        dirty = self._cache_version != self._written_version
        touch = self._touch_pending and (self._last_write is None or now - self._last_write >= TOUCH_SECONDS)
        if not (dirty or touch):
            return None, 0
        feeds = [{"id": f.id, "name": f.name, "color": f.color, "last_ok": f.last_ok, "last_error": f.last_error}
                 for f in (self._feeds[i] for i in self._order)]
        events = {f.id: list(f.events) for f in self._feeds.values()}
        return calendar_cache.build_cache(feeds, events, _iso(self._wall())), self._cache_version

    def _write(self, document: Dict[str, Any], version: int, now: float) -> None:
        try:
            with self._cache_lock:
                calendar_cache.write_cache(self._cache_path, document)
        except Exception as exc:  # noqa: BLE001
            if not self._write_failing:
                self._write_failing = True
                log.error("cannot write the calendar cache: %s", type(exc).__name__)
            with self._cond:
                self._cache_version += 1                # tried again on the next step
            return
        self._write_failing = False
        with self._cond:
            self._written_version = version             # a change made while writing keeps its own, newer version
            self._touch_pending = False
            self._last_write = now


def _iso(value: datetime) -> str:
    return value.replace(microsecond=0).isoformat()


def _naive_iso(value: Any) -> bool:
    """True for a naive ISO date-time string (what `_iso` writes); the stamps are compared as text, which is only
    right for that one shape."""
    try:
        return isinstance(value, str) and datetime.fromisoformat(value).tzinfo is None and len(value) == 19
    except ValueError:
        return False


def _short(message: str, url: str) -> str:
    """An error phrase for the status and the cache: the URL (if it slipped in) removed, cut to MAX_ERROR_CHARS."""
    text = " ".join(str(message).split())
    if url:
        text = text.replace(url, "<url>")
    return text[:MAX_ERROR_CHARS]

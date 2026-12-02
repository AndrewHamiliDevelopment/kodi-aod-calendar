"""Keeps the Claude status of the TV up to date: a scheduler thread, one short-lived daemon worker per fetch.

Who does what
 * `ClaudePoller.step()` is the whole scheduling logic and runs on the scheduler thread (`start()`); tests call it directly
   with an injected clock, fetch function and `spawn`. A worker runs ONE `bridge_fetch.fetch` and hands the result back; the
   scheduler never waits for a fetch, so a slow bridge never delays anything else.
 * The scheduler is the only thread that publishes (the injected `publish(summary_or_None)`), and only when the summary
   differs from the one it last published. The service wires `publish` to `ipc.publish_claude_status`.

When it polls (the display gate)
 * "Display open" means an AOD window is up and beating (`display_open()`, the service passes `ipc.is_aod_window_alive`,
   so a stale flag left by a killed script does not count). Only then is the bridge polled, every `poll_seconds`, and only then is
   anything published: the TV is the only reader, so a closed display costs no traffic, no token on the wire and no property.
 * Opening the display polls at once (never sooner than the retry time of a failure, so opening and closing cannot hammer
   the bridge); closing it clears the property.
 * Saving a changed configuration (or enabling it) while the display is closed makes ONE probe fetch, so the web page can say
   whether the settings work. After that the poller waits for the display.
 * A disabled poller does nothing at all; an enabled one wakes once a second to look at the display.

What it publishes (`claude_summary`; the display reads the "s" field)
 * a fresh answer: "ok" (counts and agents) or "source" (the bridge's own source has nothing usable: shown as unknown,
   never as idle);
 * transient failures (unreachable, timeout, server error, rate limit, a bad answer): the last good summary keeps showing
   until `stale_after_seconds` after the last good answer, then "offline" with the reason and the time of that answer;
 * a failure only the user can fix (wrong token, wrong host name for the bridge, a redirect, an unsupported version, no url
   or token set): "offline" at once, because old data from before the problem would mislead;
 * nothing is published while there is no answer yet and no failure either (the display just opened).

Retries
 * after a failure the next try is `poll_seconds` * 2^(failures-1) later, never more than 60 s, with up to 20 % jitter, and
   not before a 429's `Retry-After`;
 * the bridge locks a client out after 10 wrong tokens in a minute, so after a 401 or 403 (and any other problem that only
   a configuration change fixes) it tries again only every 60 s. A changed configuration retries at once;
 * a fetch that outlives `bridge_fetch.TOTAL_DEADLINE` plus two seconds (a name lookup cannot be interrupted) is written off
   as a timeout; no second fetch starts while its worker is still alive, so threads cannot pile up.

Secrets: the token lives in `BridgeSettings` (masked repr) and the worker's closure, and goes nowhere else. Logs hold the
scheme, host and port of the URL (`bridge_fetch.mask_url`), a reason code and a fixed sentence, each distinct problem once
until it recovers. Exceptions are logged by type only. The thread is a daemon and `stop()` joins it for a bounded time.
"""
from __future__ import annotations

import random
import threading
import time
import traceback
from datetime import datetime
from typing import Any, Callable, Dict, Optional

from resources.lib import bridge_fetch, bridge_model, claude_summary, config, log
from resources.lib.bridge_fetch import FetchResult
from resources.lib.bridge_model import (
    AUTH_REASONS, BAD_RESPONSE, CONFIG_REASONS, INVALID_CONFIG, RATE_LIMITED, TIMEOUT)

DISPLAY_CHECK_SECONDS = 1.0        # how often an enabled poller looks at the display
MAX_BACKOFF = 60.0                 # the longest wait after a transient failure
CONFIG_RETRY = 60.0                # the wait after a failure that only a configuration change fixes (the bridge's auth lockout)
JITTER = 0.2                       # a backoff is stretched by up to this fraction
MIN_RATE_LIMIT_WAIT = 10.0         # a 429 without a usable Retry-After
FLIGHT_GRACE = 2.0                 # a fetch is written off this long after its own deadline
MAX_WAIT = 3600.0                  # a disabled poller sleeps this long (a configuration change wakes it)
STOP_JOIN_SECONDS = 2.0
STEP_ERROR_WAIT = 5.0

Publish = Callable[[Optional[claude_summary.Summary]], None]
Spawn = Callable[[Callable[[], None]], None]


class BridgeSettings:
    """The `claude_bridge` section as the poller sees it. The token is in here, so the repr never shows it."""
    __slots__ = ("enabled", "url", "token", "poll_seconds", "stale_after_seconds")

    def __init__(self, enabled: bool = False, url: str = "", token: str = "",
                 poll_seconds: int = config.DEFAULT_BRIDGE_POLL_SECONDS,
                 stale_after_seconds: int = config.DEFAULT_BRIDGE_STALE_SECONDS) -> None:
        self.enabled, self.url, self.token = bool(enabled), url, token
        self.poll_seconds, self.stale_after_seconds = poll_seconds, stale_after_seconds

    @classmethod
    def from_config(cls, section: Any) -> "BridgeSettings":
        """Tolerant of a section that is missing, partial or of the wrong type: a poller must not trust what it cannot check."""
        if not isinstance(section, dict):
            return cls()

        def number(key: str, low: int, high: int, default: int) -> int:
            value = section.get(key)
            return value if isinstance(value, int) and not isinstance(value, bool) and low <= value <= high else default

        url, token = section.get("url"), section.get("token")
        return cls(section.get("enabled") is True, url if isinstance(url, str) else "", token if isinstance(token, str) else "",
                   number("poll_seconds", config.MIN_BRIDGE_POLL_SECONDS, config.MAX_BRIDGE_POLL_SECONDS,
                          config.DEFAULT_BRIDGE_POLL_SECONDS),
                   number("stale_after_seconds", config.MIN_BRIDGE_STALE_SECONDS, config.MAX_BRIDGE_STALE_SECONDS,
                          config.DEFAULT_BRIDGE_STALE_SECONDS))

    @property
    def configured(self) -> bool:
        return bool(self.url and self.token)

    def same_target(self, other: "BridgeSettings") -> bool:
        """The same bridge and the same credentials: nothing learned from one is wrong for the other."""
        return self.url == other.url and self.token == other.token

    def __eq__(self, other: object) -> bool:
        return isinstance(other, BridgeSettings) and all(getattr(self, k) == getattr(other, k) for k in self.__slots__)

    __hash__ = None  # type: ignore[assignment]

    def __repr__(self) -> str:
        return "BridgeSettings(enabled=%s, url=%s, token=%s, poll_seconds=%s, stale_after_seconds=%s)" % (
            self.enabled, bridge_fetch.mask_url(self.url) if self.url else "-", "<set>" if self.token else "<unset>",
            self.poll_seconds, self.stale_after_seconds)


def failure_delay(reason: str, failures: int, poll_seconds: float, retry_after: Optional[int] = None,
                  rand: Callable[[], float] = random.random) -> float:
    """Seconds until the next try after a failed fetch (see the module docstring). `failures` counts this one."""
    if reason in CONFIG_REASONS:
        return CONFIG_RETRY
    delay = min(MAX_BACKOFF, poll_seconds * (2 ** min(max(failures, 1) - 1, 10)))
    delay = min(MAX_BACKOFF, delay * (1.0 + JITTER * rand()))
    if reason == RATE_LIMITED:
        delay = max(delay, float(retry_after) if retry_after else MIN_RATE_LIMIT_WAIT)
    return delay


class ClaudePoller:
    def __init__(self, get_section: Callable[[], Any], display_open: Callable[[], bool], publish: Publish,
                 fetch: Callable[..., FetchResult] = bridge_fetch.fetch,
                 mono: Callable[[], float] = time.monotonic, wall: Callable[[], datetime] = datetime.now,
                 spawn: Optional[Spawn] = None, rand: Callable[[], float] = random.random,
                 flight_limit: float = bridge_fetch.TOTAL_DEADLINE + FLIGHT_GRACE) -> None:
        self._get_section, self._display_open, self._publish = get_section, display_open, publish
        self._fetch, self._mono, self._wall, self._rand = fetch, mono, wall, rand
        self._spawn = spawn if spawn is not None else self._spawn_thread
        self._flight_limit = flight_limit
        self._cond = threading.Condition(threading.Lock())      # guards everything below
        self._stop = threading.Event()
        self._thread = None                      # type: Optional[threading.Thread]
        self._dirty = True                       # the configuration is read on the next step
        self._wake = False
        self._closed = False                     # after stop(): nothing is published any more
        self._settings = BridgeSettings()
        self._known = False                      # the first configuration has been adopted
        self._gen = 0                            # raised when the target changes or the poller is disabled: late results are dropped
        self._open = False                       # the display, as of the last step
        self._probe = False                      # one fetch is wanted although the display is closed
        self._next_due = None                    # type: Optional[float]
        self._retry_at = 0.0                     # no fetch before this (monotonic seconds)
        self._in_flight = False
        self._flight = 0                         # id of the fetch that counts; a written-off one no longer matches
        self._flight_start = 0.0
        self._alive = 0                          # workers that have not returned (a written-off one still counts)
        self._reset_answers()
        self._published = None                   # type: Optional[claude_summary.Summary]
        self._publish_failing = False
        self._step_failing = False
        self._config_failing = False

    def _reset_answers(self) -> None:
        self._etag = None                        # type: Optional[str]
        self._good = None                        # type: Optional[claude_summary.Summary]
        self._good_mono = 0.0
        self._good_wall = None                   # type: Optional[datetime]
        self._attempt_wall = None                # type: Optional[datetime]
        self._failures = 0
        self._reason = None                      # type: Optional[str]
        self._http = None                        # type: Optional[int]
        self._source = None                      # type: Optional[str]
        self._source_code = None                 # type: Optional[str]
        self._counts = None                      # type: Optional[Dict[str, int]]
        self._logged_reason = None               # type: Optional[str]
        self._logged_source = None               # type: Optional[tuple]

    # -- lifecycle ---------------------------------------------------------------------------------------------

    def start(self) -> None:
        """Start the scheduler thread. Never raises."""
        try:
            if self._thread is not None:
                return
            thread = threading.Thread(target=self._run, name="alarmclock-claude", daemon=True)
            self._thread = thread
            thread.start()
        except Exception:  # noqa: BLE001
            log.error("cannot start the Claude status poller: %s", traceback.format_exc())

    def stop(self, timeout: float = STOP_JOIN_SECONDS) -> None:
        """Stop the scheduler, tell a running fetch to give up and clear what the TV shows; waits at most `timeout`
        seconds. Never raises."""
        try:
            self._stop.set()
            with self._cond:
                self._closed = True
                self._cond.notify_all()
            thread = self._thread
            if thread is not None and thread is not threading.current_thread():
                thread.join(timeout)
                if thread.is_alive():
                    log.warning("the Claude status poller did not stop within %.1f seconds: carrying on", timeout)
            self._clear_published()
        except Exception:  # noqa: BLE001
            log.error("cannot stop the Claude status poller: %s", traceback.format_exc())

    def _clear_published(self) -> None:
        try:
            self._publish(None)
        except Exception as exc:  # noqa: BLE001
            log.error("cannot clear the Claude status: %s", type(exc).__name__)
        self._published = None

    # -- calls from other threads (never block on I/O) -----------------------------------------------------------

    def config_changed(self) -> None:
        """The `claude_bridge` section may have changed: the scheduler re-reads it on its next step."""
        with self._cond:
            self._dirty = True
            self._wake = True
            self._cond.notify_all()

    def status(self) -> Dict[str, Any]:
        """What the web page shows (`GET /api/claude-bridge` `status`): secret-free, fixed words and numbers."""
        with self._cond:
            now = self._mono()
            settings = self._settings
            shown = self._shown(now, gate=False)
            if not settings.enabled:
                polling = "off"
            elif not settings.configured:
                polling = "needs_setup"
            else:
                polling = "active" if self._open else "waiting"
            attempted = self._attempt_wall is not None
            result = None
            if attempted:
                result = "error" if self._failures else ("source" if shown is not None and shown.status == claude_summary.SOURCE
                                                         else "ok")
            reason = self._reason or (INVALID_CONFIG if polling == "needs_setup" else None)
            return {
                "polling": polling,
                "display_open": self._open,
                "fetching": self._in_flight,
                "result": result,
                "reason": reason,
                "message": bridge_model.explain(reason, settings.url) if reason else None,
                "http_status": self._http,
                "last_ok": _iso(self._good_wall) if self._good_wall is not None else None,
                "last_attempt": _iso(self._attempt_wall) if attempted else None,
                "stale": bool(self._good is not None and now - self._good_mono > settings.stale_after_seconds),
                "source": self._source,
                "source_code": self._source_code,
                "counts": dict(self._counts) if self._counts is not None else None,
                "shows": shown.status if shown is not None else None,
            }

    def test(self, url: str, token: str) -> Dict[str, Any]:
        """One fetch with the given (already validated) url and token, on the caller's thread (at most
        `bridge_fetch.TOTAL_DEADLINE` seconds), independent of the poller's own state. The answer is secret-free. Never
        raises."""
        try:
            result = self._fetch(url, token, None, self._stop.is_set)
        except Exception as exc:  # noqa: BLE001
            log.debug("claude bridge test: unexpected %s", type(exc).__name__)
            result = FetchResult.failed(BAD_RESPONSE)
        snapshot = result.snapshot
        reason = result.reason if result.kind == bridge_fetch.ERROR else None
        return {
            "ok": result.kind == bridge_fetch.OK,
            "reason": reason,
            "message": bridge_model.explain(reason, url) if reason else None,
            "http_status": result.http_status,
            "source": snapshot.source if snapshot is not None else None,
            "source_code": snapshot.source_code if snapshot is not None else None,
            "counts": dict(snapshot.counts) if snapshot is not None else None,
            "elapsed_ms": int(max(0.0, result.elapsed) * 1000),
        }

    # -- the scheduler ------------------------------------------------------------------------------------------------

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                wait = self.step()
                self._step_failing = False
            except Exception:  # noqa: BLE001  (a bug must not end the thread)
                if not self._step_failing:
                    self._step_failing = True
                    log.error("Claude status poller step failed: %s", traceback.format_exc())
                wait = STEP_ERROR_WAIT
            with self._cond:
                if not self._stop.is_set() and not self._wake:
                    self._cond.wait(wait)
                self._wake = False

    def step(self) -> float:
        """One scheduling pass: adopt a changed configuration, follow the display, start a fetch when one is due, publish
        what changed. Returns how long to sleep (seconds). Public so tests can drive it with a fake clock."""
        section, read = None, False
        with self._cond:
            read, self._dirty = self._dirty, False
        if read:
            section = self._read_section()
        open_now = self._read_display()
        job = None                   # type: Optional[Callable[[], None]]
        with self._cond:
            now = self._mono()
            if read:
                if section is None:
                    self._dirty = True                  # unreadable: look again on the next pass
                else:
                    self._adopt(BridgeSettings.from_config(section), now)
            self._follow_display(open_now, now)
            self._write_off_stuck_fetch(now)
            job = self._start_if_due(now)
            summary = self._shown(now, gate=True)
            wait = self._wait(now)
            if self._dirty:
                wait = min(wait, STEP_ERROR_WAIT)
        if job is not None:
            self._launch(job)
        self._publish_if_changed(summary)
        return wait

    def _read_section(self) -> Any:
        try:
            section = self._get_section()
        except Exception as exc:  # noqa: BLE001
            if not self._config_failing:
                self._config_failing = True
                log.error("cannot read the Claude bridge settings: %s", type(exc).__name__)
            return None
        self._config_failing = False
        return section

    def _read_display(self) -> bool:
        try:
            return bool(self._display_open())
        except Exception:  # noqa: BLE001
            return False

    # -- state changes (all with the lock held) ---------------------------------------------------------------------

    def _adopt(self, new: BridgeSettings, now: float) -> None:
        old, first = self._settings, not self._known
        self._known = True
        if not first and new == old:
            return
        self._settings = new
        if not new.enabled:
            if old.enabled and not first:
                log.info("Claude status: switched off")
            self._gen += 1
            self._reset_answers()
            self._next_due, self._probe, self._in_flight, self._retry_at = None, False, False, 0.0
            self._flight += 1
            self._wake = True
            return
        if first or not old.enabled or not old.same_target(new):
            if not first and old.enabled and old.configured:
                log.info("Claude status: the bridge settings changed")
            self._gen += 1
            self._flight += 1
            self._in_flight = False
            self._reset_answers()
            self._retry_at = 0.0
            if first or not old.enabled:
                self._log_enabled(new)
            if not new.configured:
                log.warning("Claude status: enabled, but the url or the token is not set")
        if new.configured:
            if first or not old.enabled or not old.same_target(new):
                self._probe = not self._open       # one fetch to learn whether the settings work; an open display polls anyway
            elif old.poll_seconds != new.poll_seconds and not self._failures and self._good is not None:
                self._retry_at = min(self._retry_at, self._good_mono + float(new.poll_seconds))
            self._next_due = max(now, self._retry_at) if not self._in_flight else None
        else:
            self._next_due, self._probe = None, False
        self._wake = True

    @staticmethod
    def _log_enabled(settings: BridgeSettings) -> None:
        if settings.configured:
            log.info("Claude status: enabled for %s, polling every %d s while the display is open",
                     bridge_fetch.mask_url(settings.url), settings.poll_seconds)

    def _follow_display(self, open_now: bool, now: float) -> None:
        if open_now == self._open:
            return
        self._open = open_now
        if not self._settings.enabled or not self._settings.configured:
            return
        if open_now:
            self._probe = False
            if not self._in_flight:
                self._next_due = max(now, self._retry_at)
        elif not self._probe and not self._in_flight:
            self._next_due = None

    def _write_off_stuck_fetch(self, now: float) -> None:
        if not self._in_flight or now - self._flight_start <= self._flight_limit:
            return
        self._flight += 1                               # whatever the worker returns later is dropped
        self._in_flight = False
        log.warning("claude bridge %s: a fetch did not end in time; written off", bridge_fetch.mask_url(self._settings.url))
        self._record_failure(TIMEOUT, None, None, now)

    def _start_if_due(self, now: float) -> Optional[Callable[[], None]]:
        settings = self._settings
        if not settings.enabled or not settings.configured or self._in_flight or self._next_due is None:
            return None
        if not (self._open or self._probe) or self._next_due > now or self._alive > 0:
            return None
        self._in_flight, self._flight_start, self._next_due = True, now, None
        self._flight += 1
        self._alive += 1
        return self._job(self._flight, self._gen, settings.url, settings.token, self._etag)

    def _wait(self, now: float) -> float:
        waits = [MAX_WAIT]
        settings = self._settings
        if settings.enabled:
            waits.append(DISPLAY_CHECK_SECONDS)
        if self._next_due is not None and not self._in_flight and (self._open or self._probe):
            waits.append(max(0.05, self._next_due - now) if self._alive == 0 else DISPLAY_CHECK_SECONDS)
        if self._in_flight:
            waits.append(max(0.05, self._flight_start + self._flight_limit - now + 0.05))
        if self._good is not None and self._failures and self._open:
            left = self._good_mono + settings.stale_after_seconds - now
            if left > 0:
                waits.append(max(0.05, left + 0.05))
        return min(waits)

    # -- what the TV shows --------------------------------------------------------------------------------------------------

    def _shown(self, now: float, gate: bool) -> Optional[claude_summary.Summary]:
        """The summary for the current state (lock held). With `gate`, nothing while the poller is off or the display is
        closed."""
        settings = self._settings
        if not settings.enabled or (gate and not self._open):
            return None
        stamp = claude_summary.minute_stamp(self._good_wall) if self._good_wall is not None else None
        if not settings.configured:
            return claude_summary.offline(INVALID_CONFIG)
        if self._failures and self._reason in CONFIG_REASONS:
            return claude_summary.offline(self._reason, stamp)
        if self._good is not None and now - self._good_mono <= settings.stale_after_seconds:
            return self._good
        if self._failures and self._reason:
            return claude_summary.offline(self._reason, stamp)
        return None                                     # no answer and no failure yet: say nothing rather than guess

    def _publish_if_changed(self, summary: Optional[claude_summary.Summary]) -> None:
        if self._closed or summary == self._published:
            return
        try:
            self._publish(summary)
        except Exception as exc:  # noqa: BLE001  (a broken sink must not stop the scheduler; it is tried again next step)
            if not self._publish_failing:
                self._publish_failing = True
                log.error("cannot publish the Claude status: %s", type(exc).__name__)
            return
        self._publish_failing = False
        self._published = summary

    # -- fetching ---------------------------------------------------------------------------------------------------------------

    @staticmethod
    def _spawn_thread(job: Callable[[], None]) -> None:
        thread = threading.Thread(target=job, name="alarmclock-claude-fetch", daemon=True)
        thread.start()

    def _launch(self, job: Callable[[], None]) -> None:
        try:
            self._spawn(job)
        except Exception as exc:  # noqa: BLE001  (no thread could be started: try again later)
            log.error("cannot start a Claude status fetch: %s", type(exc).__name__)
            with self._cond:
                self._alive = max(0, self._alive - 1)
                self._in_flight = False
                self._next_due = self._mono() + STEP_ERROR_WAIT

    def _job(self, flight: int, gen: int, url: str, token: str, etag: Optional[str]) -> Callable[[], None]:
        def run() -> None:
            self._work(flight, gen, url, token, etag)
        return run

    def _work(self, flight: int, gen: int, url: str, token: str, etag: Optional[str]) -> None:
        """Fetch once (a worker thread, or inline in tests). Never raises."""
        try:
            abort = lambda: self._stop.is_set() or self._flight != flight or self._gen != gen  # noqa: E731
            try:
                result = self._fetch(url, token, etag, abort)
            except Exception as exc:  # noqa: BLE001  (a fetch function must not raise, but a bug must not hang the poller)
                log.debug("claude bridge fetch: unexpected %s", type(exc).__name__)
                result = FetchResult.failed(BAD_RESPONSE)
            if not self._stop.is_set():
                self._finish(flight, gen, result)
        except Exception:  # noqa: BLE001
            log.error("Claude status worker failed: %s", traceback.format_exc())
            with self._cond:
                if self._flight == flight and self._gen == gen:
                    self._in_flight = False
                    self._next_due = self._mono() + STEP_ERROR_WAIT
        finally:
            with self._cond:
                self._alive = max(0, self._alive - 1)
                self._wake = True
                self._cond.notify_all()

    def _finish(self, flight: int, gen: int, result: FetchResult) -> None:
        notes = []          # type: list
        with self._cond:
            if self._flight != flight or self._gen != gen:
                return                                  # written off, or the settings changed while it ran
            now = self._mono()
            self._in_flight = False
            if result.kind == bridge_fetch.ERROR and result.reason == bridge_model.ABORTED:
                self._next_due = now + STEP_ERROR_WAIT          # not an answer: nothing is recorded, try again soon
                self._wake = True
                return
            self._attempt_wall = self._wall()
            if result.kind == bridge_fetch.ERROR:
                notes = self._record_failure(result.reason or BAD_RESPONSE, result.http_status, result.retry_after, now)
            elif result.kind == bridge_fetch.NOT_MODIFIED and self._good is None:
                notes = self._record_failure(BAD_RESPONSE, result.http_status, None, now)     # "unchanged" with nothing to be unchanged
            else:
                notes = self._record_success(result, now)
            self._wake = True
            self._cond.notify_all()
        for emit, args in notes:
            emit(*args)

    def _record_success(self, result: FetchResult, now: float) -> list:
        notes = []          # type: list
        masked = bridge_fetch.mask_url(self._settings.url)
        if self._logged_reason is not None:
            notes.append((log.info, ("claude bridge %s: reachable again", masked)))
            self._logged_reason = None
        self._failures, self._reason, self._http = 0, None, result.http_status
        if result.kind == bridge_fetch.OK and result.snapshot is not None:
            snapshot = result.snapshot
            self._etag = result.etag
            self._good = claude_summary.for_snapshot(snapshot)
            self._source, self._source_code = snapshot.source, snapshot.source_code
            self._counts = dict(snapshot.counts)
            seen = (snapshot.source, snapshot.source_code)
            if seen != self._logged_source:
                if snapshot.source != "ok" or self._logged_source is not None:
                    notes.append((log.info, ("claude bridge %s: its data source is %s%s", masked, snapshot.source,
                                             " (%s)" % snapshot.source_code if snapshot.source_code else "")))
                self._logged_source = seen
        self._good_mono, self._good_wall = now, self._wall()
        self._probe = False
        self._retry_at = now + float(self._settings.poll_seconds)
        self._next_due = self._retry_at if self._open else None
        return notes

    def _record_failure(self, reason: str, http: Optional[int], retry_after: Optional[int], now: float) -> list:
        notes = []          # type: list
        self._failures += 1
        self._reason, self._http = reason, http
        if self._attempt_wall is None:
            self._attempt_wall = self._wall()
        delay = failure_delay(reason, self._failures, self._settings.poll_seconds, retry_after, self._rand)
        self._retry_at = now + delay
        self._probe = False
        self._next_due = self._retry_at if self._open else None
        if reason in CONFIG_REASONS:
            self._etag = None
        if self._logged_reason != reason:
            self._logged_reason = reason
            notes.append((log.warning, ("claude bridge %s: %s Retrying in about %d s.", bridge_fetch.mask_url(self._settings.url),
                                        bridge_model.explain(reason, self._settings.url), int(delay))))
        return notes


def _iso(value: datetime) -> str:
    return value.replace(microsecond=0).isoformat()

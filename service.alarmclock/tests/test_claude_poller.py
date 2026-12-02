"""ClaudePoller: scheduling, the display gate, backoff, staleness, no overlap, shutdown and secrecy, with an injected clock,
fetch function and spawn (no sockets, no real waiting). One test starts the real thread."""
from __future__ import annotations

import threading
import time
from datetime import datetime, timedelta

import pytest
import xbmc

from resources.lib import bridge_fetch, bridge_model, claude_poller, claude_summary as cs
from resources.lib.bridge_fetch import FetchResult
from resources.lib.claude_poller import BridgeSettings, ClaudePoller, failure_delay

TOKEN = "TOK-s3cret-0123456789abcdef"
URL = "http://192.168.1.20:8787"
BASE_WALL = datetime(2026, 12, 2, 10, 15, 4)
START = 1000.0


def section(**over):
    base = {"enabled": True, "url": URL, "token": TOKEN, "poll_seconds": 5, "stale_after_seconds": 30}
    base.update(over)
    return base


def snap(source="ok", code=None, **counts):
    body = {"working": 0, "needs_you": 0, "idle": 0, "done": 0, "failed": 0, "stopped": 0}
    body.update(counts)
    rows = [{"alias": "%s%d" % (state, i), "state": state} for state, n in counts.items() for i in range(n)]
    body["total"] = sum(body.values())
    return bridge_model.parse_snapshot({
        "v": 1, "generatedAt": "2026-12-02T10:15:04.512Z", "sources": {"cli": {"status": source, "lastOkAt": None, "code": code}},
        "counts": body, "agents": rows, "aged": 0, "truncated": False})


def good(etag='W/"e1"', source="ok", code=None, **counts):
    counts = counts or {"working": 2, "needs_you": 1}
    return FetchResult(bridge_fetch.OK, http_status=200, snapshot=snap(source, code, **counts), etag=etag)


def unchanged(etag='W/"e1"'):
    return FetchResult(bridge_fetch.NOT_MODIFIED, http_status=304, etag=etag)


def failed(reason, http=None, retry_after=None):
    return FetchResult.failed(reason, http, retry_after)


class Harness:
    """A poller on a fake clock. `results` is a queue of FetchResult (or callables returning one); when it is empty
    `default` answers. `inline` runs a worker inside spawn; otherwise jobs wait in `jobs` until `run_jobs()`."""

    def __init__(self, enabled=True, display=True, inline=True, results=None, default=None, rand=0.0, **over):
        self.t = START
        self.section = section(enabled=enabled, **over)
        self.section_error = None
        self.display = display
        self.inline = inline
        self.rand = rand
        self.published = []
        self.publish_error = None
        self.calls = []
        self.results = list(results or [])
        self.default = default if default is not None else good()
        self.jobs = []
        self.started = False
        self.poller = ClaudePoller(self._section, lambda: self.display, self._publish, fetch=self._fetch,
                                   mono=lambda: self.t, wall=lambda: BASE_WALL + timedelta(seconds=self.t - START),
                                   spawn=self._spawn, rand=lambda: self.rand, flight_limit=5.0)

    # fakes
    def _section(self):
        if self.section_error is not None:
            raise self.section_error
        return dict(self.section)

    def _publish(self, summary):
        if self.publish_error is not None:
            raise self.publish_error
        self.published.append(summary)

    def _fetch(self, url, token, etag, abort):
        self.calls.append((self.t, url, token, etag, abort()))
        item = self.results.pop(0) if self.results else self.default
        return item() if callable(item) else item

    def _spawn(self, job):
        if self.inline:
            job()
        else:
            self.jobs.append(job)

    # driving
    def step(self):
        self.started = True
        wait = self.poller.step()
        self.poller.step()                                   # a result that arrived inline is published by the second pass
        return wait

    def change(self, **over):
        self.section.update(over)
        self.poller.config_changed()

    def run_until(self, end, tick=1.0):
        """Step now (the first time) and then once per `tick` until the clock reaches `end`."""
        if not self.started:
            self.step()
        while self.t < end:
            self.t += tick
            self.step()

    def run_jobs(self):
        jobs, self.jobs = self.jobs, []
        for job in jobs:
            job()

    @property
    def times(self):
        return [call[0] for call in self.calls]

    @property
    def urls(self):
        return [call[1] for call in self.calls]

    def shown(self):
        """The newest thing published (None when nothing, or a clear, was last)."""
        return self.published[-1] if self.published else None


@pytest.fixture
def lines(monkeypatch):
    seen = []
    monkeypatch.setattr(xbmc, "log", lambda msg, level=xbmc.LOGDEBUG: seen.append(msg))
    return seen


# --- settings -----------------------------------------------------------------------------------------------------

def test_settings_are_read_tolerantly_from_whatever_the_config_holds():
    assert BridgeSettings.from_config(None) == BridgeSettings()
    assert BridgeSettings.from_config("x") == BridgeSettings()
    s = BridgeSettings.from_config({"enabled": "yes", "url": 5, "token": None, "poll_seconds": True, "stale_after_seconds": 9999})
    assert (s.enabled, s.url, s.token, s.poll_seconds, s.stale_after_seconds) == (False, "", "", 5, 30)
    s = BridgeSettings.from_config(section(poll_seconds=2, stale_after_seconds=300))
    assert (s.enabled, s.url, s.token, s.poll_seconds, s.stale_after_seconds) == (True, URL, TOKEN, 2, 300) and s.configured
    assert not BridgeSettings.from_config(section(token="")).configured and not BridgeSettings.from_config(section(url="")).configured


def test_the_settings_repr_never_shows_the_token_and_masks_the_url():
    text = repr(BridgeSettings.from_config(section(url="http://192.168.1.20:8787")))
    assert TOKEN not in text and "<set>" in text and "192.168.1.20:8787" in text
    assert "<unset>" in repr(BridgeSettings.from_config(section(token="")))
    assert TOKEN not in str(BridgeSettings.from_config(section()))


def test_settings_compare_by_value_and_are_not_hashable():
    assert BridgeSettings.from_config(section()) == BridgeSettings.from_config(section())
    assert BridgeSettings.from_config(section()) != BridgeSettings.from_config(section(poll_seconds=6))
    with pytest.raises(TypeError):
        hash(BridgeSettings())


# --- retry delays ----------------------------------------------------------------------------------------------------

def test_a_failure_backs_off_from_the_poll_interval_up_to_a_minute():
    assert [failure_delay("unreachable", n, 5, rand=lambda: 0.0) for n in range(1, 8)] == [5, 10, 20, 40, 60, 60, 60]
    assert failure_delay("timeout", 1, 2, rand=lambda: 0.0) == 2 and failure_delay("timeout", 3, 30, rand=lambda: 0.0) == 60


def test_jitter_stretches_a_delay_by_at_most_a_fifth_and_never_past_the_cap():
    assert failure_delay("unreachable", 1, 5, rand=lambda: 1.0) == pytest.approx(6.0)
    assert failure_delay("unreachable", 1, 5, rand=lambda: 0.5) == pytest.approx(5.5)
    assert failure_delay("unreachable", 9, 5, rand=lambda: 1.0) == 60


@pytest.mark.parametrize("reason", bridge_model.CONFIG_REASONS)
def test_a_problem_only_the_user_can_fix_is_retried_once_a_minute(reason):
    assert [failure_delay(reason, n, 5, rand=lambda: 0.7) for n in (1, 2, 9)] == [60, 60, 60]


def test_a_rate_limit_waits_for_its_retry_after_or_at_least_ten_seconds():
    assert failure_delay("rate_limited", 1, 5, 30, rand=lambda: 0.0) == 30
    assert failure_delay("rate_limited", 1, 5, None, rand=lambda: 0.0) == 10
    assert failure_delay("rate_limited", 1, 5, 2, rand=lambda: 0.0) == 5
    assert failure_delay("rate_limited", 9, 5, 7, rand=lambda: 0.0) == 60


# --- off, and the display gate ------------------------------------------------------------------------------------------

def test_a_disabled_poller_does_nothing_and_sleeps_for_an_hour():
    h = Harness(enabled=False)
    assert h.step() == claude_poller.MAX_WAIT
    h.run_until(START + 60)
    assert h.calls == [] and h.published == [] and h.poller.status()["polling"] == "off"


def test_an_enabled_poller_looks_at_the_display_every_second_at_most():
    h = Harness(display=False)
    assert h.step() <= claude_poller.DISPLAY_CHECK_SECONDS


def test_with_the_display_closed_there_is_one_probe_and_then_nothing():
    h = Harness(display=False)
    h.run_until(START + 120)
    assert len(h.calls) == 1 and h.published == []
    status = h.poller.status()
    assert (status["polling"], status["result"], status["display_open"], status["source"]) == ("waiting", "ok", False, "ok")
    assert status["counts"] == {"working": 2, "needs_you": 1, "idle": 0, "done": 0, "failed": 0, "stopped": 0}


def test_opening_the_display_polls_at_once_and_publishes_the_summary():
    h = Harness(display=False)
    h.run_until(START + 10)
    h.display = True
    h.t += 1
    h.step()
    assert len(h.calls) == 2 and h.calls[1][0] == START + 11
    assert h.shown() == cs.for_snapshot(snap(working=2, needs_you=1))
    assert h.shown().status == "ok" and h.shown().counts == (1, 0, 2, 0, 0, 0)


def test_an_open_display_is_polled_every_poll_seconds():
    h = Harness()
    h.run_until(START + 30)
    assert h.times == [START, START + 5, START + 10, START + 15, START + 20, START + 25, START + 30]


def test_the_poll_interval_comes_from_the_settings():
    h = Harness(poll_seconds=2)
    h.run_until(START + 6)
    assert h.times == [START, START + 2, START + 4, START + 6]


def test_nothing_is_fetched_before_it_is_due():
    h = Harness()
    h.step()
    h.t += 4.9
    h.step()
    assert len(h.calls) == 1
    h.t += 0.1
    h.step()
    assert len(h.calls) == 2


def test_closing_the_display_clears_the_property_and_stops_the_polling():
    h = Harness()
    h.step()
    assert h.shown() is not None
    h.display = False
    h.t += 1
    h.step()
    assert h.published[-1] is None
    h.run_until(START + 60)
    assert len(h.calls) == 1 and h.published[-1] is None


def test_closing_and_reopening_quickly_does_not_fetch_before_the_next_poll_is_due():
    h = Harness()
    h.step()
    h.t += 1
    h.display = False
    h.step()
    h.t += 1
    h.display = True
    h.step()
    assert len(h.calls) == 1 and h.shown() == cs.for_snapshot(snap(working=2, needs_you=1))     # the last answer, at once
    h.run_until(START + 5)
    assert h.times == [START, START + 5]


def test_reopening_after_a_long_time_shows_nothing_stale_while_the_first_fetch_runs():
    h = Harness()
    h.step()
    h.t += 1
    h.display = False
    h.step()
    h.t += 200
    h.display = True
    h.poller.step()                                           # the fetch starts and ends inline; its result is not shown yet
    published_before_the_second_pass = list(h.published)
    assert published_before_the_second_pass == [cs.for_snapshot(snap(working=2, needs_you=1)), None]
    h.poller.step()
    assert h.shown() == cs.for_snapshot(snap(working=2, needs_you=1)) and len(h.calls) == 2


def test_a_display_check_that_raises_counts_as_closed():
    h = Harness()
    h.poller._display_open = lambda: 1 / 0
    h.run_until(START + 10)
    assert len(h.calls) == 1                                  # the probe only


# --- what is published ----------------------------------------------------------------------------------------------------

def test_nothing_is_published_until_there_is_an_answer_or_a_failure():
    h = Harness(inline=False)
    h.poller.step()
    assert len(h.jobs) == 1 and h.published == []
    h.run_jobs()
    h.poller.step()
    assert h.shown().status == "ok"


def test_an_unchanged_summary_is_not_published_again():
    h = Harness(default=good())
    h.run_until(START + 60)
    assert len(h.calls) == 13 and len(h.published) == 1


def test_a_changed_summary_is_published_again():
    h = Harness(results=[good(working=1), good(working=2), good(working=2)])
    h.run_until(START + 10)
    assert [s.counts for s in h.published] == [(0, 0, 1, 0, 0, 0), (0, 0, 2, 0, 0, 0)]


def test_a_304_keeps_the_summary_and_the_etag_is_sent_back():
    h = Harness(results=[good(etag='W/"e9"', working=1), unchanged('W/"e9"'), unchanged('W/"e9"')])
    h.run_until(START + 10)
    assert [call[3] for call in h.calls] == [None, 'W/"e9"', 'W/"e9"'] and len(h.published) == 1
    assert h.poller.status()["http_status"] == 304


def test_a_304_counts_as_fresh_so_the_data_does_not_age_out():
    h = Harness(results=[good(working=1)], default=unchanged())
    h.run_until(START + 300)
    assert h.shown().status == "ok" and h.poller.status()["stale"] is False


def test_a_304_with_nothing_to_be_unchanged_is_a_bad_response():
    h = Harness(default=unchanged())
    h.step()
    assert h.poller.status()["reason"] == "bad_response" and h.shown().status == "offline"


def test_the_bridge_source_being_down_is_published_as_unknown_not_idle():
    h = Harness(default=good(source="error", code="command_timeout", idle=0))
    h.step()
    assert h.shown() == cs.Summary("source", why="error", code="command_timeout")
    assert h.poller.status()["result"] == "source" and h.poller.status()["source_code"] == "command_timeout"


def test_a_degraded_source_with_agents_is_published_as_ok_with_a_hint():
    h = Harness(default=good(source="degraded", working=1))
    h.step()
    assert h.shown().status == "ok" and h.shown().why == "degraded"


def test_a_source_that_comes_back_is_published_as_ok_again():
    h = Harness(results=[good(source="error", code="stale"), good(working=1)])
    h.run_until(START + 5)
    assert [s.status for s in h.published] == ["source", "ok"]


# --- failures and staleness ---------------------------------------------------------------------------------------------------

def test_the_first_failure_is_published_as_offline_with_its_reason_and_no_time():
    h = Harness(default=failed("unreachable"))
    h.step()
    assert h.shown() == cs.offline("unreachable")


def test_a_transient_failure_keeps_showing_the_last_data_until_the_stale_window_ends():
    h = Harness(results=[good(working=1)], default=failed("unreachable"))
    h.run_until(START + 30)
    assert h.shown().status == "ok" and len(h.published) == 1
    h.run_until(START + 31)
    assert h.shown() == cs.offline("unreachable", "2026-12-02T10:15")
    assert h.poller.status()["stale"] is True


def test_the_stale_window_is_the_setting_and_counts_from_the_last_good_answer():
    h = Harness(results=[good(working=1)], default=failed("timeout"), stale_after_seconds=10)
    h.run_until(START + 10)
    assert h.shown().status == "ok"
    h.run_until(START + 11)
    assert h.shown().status == "offline" and h.shown().why == "timeout"


def test_a_recovery_replaces_the_offline_summary_with_fresh_data():
    h = Harness(results=[good(working=1)] + [failed("unreachable")] * 3, default=good(working=3))
    h.run_until(START + 35)
    assert h.shown() == cs.offline("unreachable", "2026-12-02T10:15")
    h.run_until(START + 41)
    assert h.shown() == cs.for_snapshot(snap(working=3))


@pytest.mark.parametrize("reason,http", [("unauthorized", 401), ("forbidden", 403), ("misdirected_host", 421),
                                         ("unsupported_version", 200), ("redirect_refused", 302)])
def test_a_problem_only_the_user_can_fix_is_published_offline_at_once_and_retried_once_a_minute(reason, http):
    h = Harness(results=[good(working=1)], default=failed(reason, http))
    h.run_until(START + 5)
    assert h.shown() == cs.offline(reason, "2026-12-02T10:15")            # not held back by the stale window
    h.run_until(START + 130)
    assert h.times == [START, START + 5, START + 65, START + 125]


def test_a_wrong_token_forgets_the_etag_so_a_fixed_token_gets_a_full_answer():
    h = Harness(results=[good(etag='W/"e1"', working=1), failed("unauthorized", 401)], default=good(etag='W/"e2"', working=1))
    h.run_until(START + 65)                                               # +65 is the slow retry; the +70 poll would send e2
    assert [call[3] for call in h.calls] == [None, 'W/"e1"', None]


@pytest.mark.parametrize("reason", ["unreachable", "timeout", "server_error", "bad_response", "too_large", "tls_error"])
def test_other_failures_back_off_from_the_poll_interval(reason):
    h = Harness(default=failed(reason))
    h.run_until(START + 200)
    assert h.times == [START, START + 5, START + 15, START + 35, START + 75, START + 135, START + 195]


def test_jitter_delays_a_retry():
    h = Harness(default=failed("unreachable"), rand=1.0)
    h.run_until(START + 8)
    assert h.times == [START, START + 6]


def test_a_429_waits_for_its_retry_after():
    h = Harness(results=[failed("rate_limited", 429, 30)], default=good(working=1))
    h.run_until(START + 34)
    assert h.times == [START, START + 30]


def test_a_429_without_a_retry_after_waits_ten_seconds():
    h = Harness(results=[failed("rate_limited", 429, None)], default=good(working=1))
    h.run_until(START + 14)
    assert h.times == [START, START + 10]


def test_a_failure_on_a_closed_display_schedules_nothing_and_publishes_nothing():
    h = Harness(display=False, default=failed("unreachable"))
    h.run_until(START + 100)
    assert len(h.calls) == 1 and h.published == []
    assert h.poller.status()["result"] == "error" and h.poller.status()["reason"] == "unreachable"


def test_opening_the_display_after_a_failure_waits_for_the_retry_time():
    h = Harness(display=False, default=failed("unauthorized", 401))
    h.step()
    h.t += 10
    h.display = True
    h.step()
    assert len(h.calls) == 1 and h.shown().why == "unauthorized"          # offline at once, no new try within the minute
    h.run_until(START + 60)
    assert h.times == [START, START + 60]


def test_a_fetch_function_that_raises_is_a_bad_response_and_the_poller_carries_on(lines):
    def boom(url, token, etag, abort):
        raise RuntimeError("boom " + token)

    h = Harness()
    h.poller._fetch = boom
    h.step()
    assert h.poller.status()["reason"] == "bad_response" and not any(TOKEN in line for line in lines)


def test_an_abort_result_is_not_a_failure_and_is_tried_again_soon():
    h = Harness(results=[failed("aborted")])
    h.step()
    assert h.poller.status()["result"] is None and h.shown() is None
    h.run_until(START + 6)
    assert len(h.calls) == 2 and h.shown().status == "ok"


# --- configuration --------------------------------------------------------------------------------------------------------------

def test_enabling_with_an_open_display_fetches_at_once():
    h = Harness(enabled=False)
    h.run_until(START + 5)
    assert h.calls == []
    h.change(enabled=True)
    h.t += 1
    h.step()
    assert h.times == [START + 6] and h.shown().status == "ok"


def test_enabling_with_a_closed_display_makes_one_probe():
    h = Harness(enabled=False, display=False)
    h.run_until(START + 5)
    h.change(enabled=True)
    h.run_until(START + 100)
    assert len(h.calls) == 1 and h.published == [] and h.poller.status()["result"] == "ok"


def test_disabling_clears_the_property_and_forgets_everything():
    h = Harness()
    h.step()
    h.change(enabled=False)
    h.t += 1
    h.step()
    assert h.published[-1] is None
    h.run_until(START + 100)
    status = h.poller.status()
    assert len(h.calls) == 1 and (status["polling"], status["result"], status["last_ok"], status["counts"]) == ("off", None, None, None)


def test_a_changed_url_starts_over_with_no_etag_and_a_fetch_at_once():
    h = Harness(results=[good(etag='W/"old"', working=1)], default=good(etag='W/"new"', working=2))
    h.step()
    h.t += 1
    h.change(url="http://192.168.1.21:8787")
    h.step()
    assert h.urls == [URL, "http://192.168.1.21:8787"] and h.calls[1][3] is None and h.calls[1][0] == START + 1
    assert h.shown().counts == (0, 0, 2, 0, 0, 0)


def test_a_changed_token_starts_over_too():
    h = Harness()
    h.step()
    h.t += 1
    h.change(token="another-token-value")
    h.step()
    assert [call[2] for call in h.calls] == [TOKEN, "another-token-value"] and h.calls[1][3] is None


def test_the_old_answer_is_not_shown_while_a_changed_target_is_being_asked():
    h = Harness(inline=False)
    h.poller.step()
    h.run_jobs()
    h.poller.step()
    assert h.shown().status == "ok"
    h.t += 1
    h.change(url="http://192.168.1.21:8787")
    h.poller.step()
    assert h.published[-1] is None


def test_a_changed_url_forgets_a_wrong_token_verdict_and_retries_at_once():
    h = Harness(results=[failed("unauthorized", 401)], default=good(working=1))
    h.step()
    h.t += 1
    h.change(url="http://192.168.1.21:8787")
    h.step()
    assert h.times == [START, START + 1] and h.shown().status == "ok"


def test_changing_only_the_interval_keeps_the_answer_and_does_not_fetch_early():
    h = Harness(poll_seconds=60)
    h.step()
    h.t += 1
    h.change(poll_seconds=30)
    h.step()
    assert len(h.calls) == 1
    h.run_until(START + 30)
    assert h.times == [START, START + 30]


def test_a_shorter_interval_takes_effect_from_the_last_answer():
    h = Harness(poll_seconds=60)
    h.step()
    h.t += 1
    h.change(poll_seconds=5)
    h.step()
    h.t += 3
    h.step()
    assert len(h.calls) == 1
    h.t += 1
    h.step()
    assert h.times == [START, START + 5]


def test_changing_only_the_interval_does_not_retry_a_failed_token_early():
    h = Harness(default=failed("unauthorized", 401))
    h.step()
    h.t += 1
    h.change(poll_seconds=3)
    h.step()
    h.run_until(START + 59)
    assert len(h.calls) == 1
    h.run_until(START + 60)
    assert len(h.calls) == 2


def test_enabled_without_a_url_or_a_token_publishes_invalid_config_and_never_fetches(lines):
    h = Harness(token="")
    h.run_until(START + 30)
    assert h.calls == [] and h.shown() == cs.offline("invalid_config")
    status = h.poller.status()
    assert (status["polling"], status["reason"], status["shows"]) == ("needs_setup", "invalid_config", "offline")
    assert status["message"] == bridge_model.explain("invalid_config")
    assert sum("url or the token is not set" in line for line in lines) == 1


def test_filling_in_the_missing_token_starts_polling():
    h = Harness(token="")
    h.step()
    h.t += 1
    h.change(token=TOKEN)
    h.step()
    assert len(h.calls) == 1 and h.shown().status == "ok"


def test_an_unreadable_configuration_is_logged_once_and_read_again_soon(lines):
    h = Harness()
    h.section_error = RuntimeError("config.json " + TOKEN)
    for _ in range(4):
        assert h.poller.step() <= claude_poller.STEP_ERROR_WAIT
    assert h.calls == [] and sum("cannot read the Claude bridge settings" in line for line in lines) == 1
    assert not any(TOKEN in line for line in lines)
    h.section_error = None
    h.step()
    assert len(h.calls) == 1


# --- overlap and stuck fetches ---------------------------------------------------------------------------------------------------

def test_there_is_never_a_second_fetch_while_one_runs():
    h = Harness(inline=False)
    for _ in range(5):
        h.poller.step()
        h.t += 1
    assert len(h.jobs) == 1 and h.poller.status()["fetching"] is True
    h.run_jobs()
    h.poller.step()
    assert len(h.calls) == 1 and h.poller.status()["fetching"] is False


def test_the_next_fetch_is_counted_from_the_end_of_the_previous_one():
    h = Harness(inline=False)
    h.poller.step()
    h.t += 3                                                   # the fetch takes three seconds
    h.run_jobs()
    h.poller.step()
    h.t += 4.9
    h.poller.step()
    assert len(h.jobs) == 0
    h.t += 0.2
    h.poller.step()
    assert len(h.jobs) == 1


def test_a_fetch_that_never_ends_is_written_off_as_a_timeout_and_no_second_one_piles_up():
    h = Harness(inline=False)
    h.poller.step()
    assert len(h.jobs) == 1
    h.t += 5.5                                                 # past the flight limit
    h.poller.step()
    status = h.poller.status()
    assert status["fetching"] is False and status["reason"] == "timeout" and h.shown() == cs.offline("timeout")
    h.t += 100
    h.poller.step()
    assert len(h.jobs) == 1                                    # the stuck worker is still alive: nothing new starts
    stuck = h.jobs[0]
    h.jobs = []
    stuck()                                                    # it finally returns: its answer is dropped
    assert h.poller.status()["reason"] == "timeout" and h.shown().status == "offline"
    h.poller.step()
    assert len(h.jobs) == 1                                    # now the next one may start
    h.run_jobs()
    h.poller.step()
    assert h.shown().status == "ok"


def test_the_abort_flag_is_raised_for_a_fetch_whose_settings_changed():
    h = Harness(inline=False)
    h.poller.step()
    h.change(url="http://192.168.1.21:8787")
    h.poller.step()
    h.run_jobs()
    assert h.calls[0][4] is True                               # the old fetch was told to give up
    assert h.published == [] and h.poller.status()["result"] is None


def test_the_abort_flag_is_clear_for_a_fetch_that_is_wanted():
    h = Harness()
    h.step()
    assert h.calls[0][4] is False


def test_a_late_answer_for_old_settings_is_dropped():
    h = Harness(inline=False, default=good(working=9))
    h.poller.step()
    old_job = h.jobs.pop()
    h.change(url="http://192.168.1.21:8787")
    h.t += 1
    h.poller.step()
    old_job()                                                  # the old fetch ends with an answer for the old url
    h.poller.step()
    assert len(h.jobs) == 1 and h.published == []               # nothing from the old answer, and the new fetch starts
    h.run_jobs()
    h.poller.step()
    assert h.urls[-1] == "http://192.168.1.21:8787" and h.shown().status == "ok"


def test_a_spawn_that_fails_is_retried_later_and_not_counted_as_a_running_fetch(lines):
    h = Harness()
    h.poller._spawn = lambda job: (_ for _ in ()).throw(RuntimeError("cannot start new thread"))
    h.poller.step()
    assert h.poller.status()["fetching"] is False and any("cannot start a Claude status fetch" in line for line in lines)
    h.poller._spawn = h._spawn
    h.run_until(START + 6)
    assert len(h.calls) == 1 and h.shown().status == "ok"


# --- publishing ------------------------------------------------------------------------------------------------------------------

def test_a_publish_that_raises_is_logged_once_and_tried_again(lines):
    h = Harness()
    h.publish_error = RuntimeError("window gone")
    h.step()
    h.step()
    assert sum("cannot publish the Claude status" in line for line in lines) == 1 and h.published == []
    h.publish_error = None
    h.step()
    assert h.shown().status == "ok"


def test_stop_clears_the_property_and_nothing_is_published_after_it():
    h = Harness()
    h.step()
    h.poller.stop()
    assert h.published[-1] is None
    count = len(h.published)
    h.display = False
    h.t += 10
    h.display = True
    h.step()
    assert len(h.published) == count


def test_stop_without_a_start_is_harmless():
    h = Harness()
    h.poller.stop()
    h.poller.stop()


def test_stop_tells_a_running_fetch_to_give_up_and_returns_quickly():
    started, seen_abort = threading.Event(), threading.Event()
    published = []

    def slow(url, token, etag, abort):
        started.set()
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if abort():
                seen_abort.set()
                return failed("aborted")
            time.sleep(0.01)
        return failed("timeout")

    poller = ClaudePoller(lambda: section(), lambda: True, published.append, fetch=slow)
    poller.start()
    try:
        assert started.wait(3)
        begun = time.monotonic()
        poller.stop()
        assert time.monotonic() - begun < 2.0
        assert seen_abort.wait(2) and published[-1] is None
    finally:
        poller.stop()


def test_the_real_thread_polls_publishes_and_follows_a_config_change():
    shown, flag = [], threading.Event()
    cfg = section()
    calls = []

    def fetch(url, token, etag, abort):
        calls.append(url)
        return good(working=len(calls))

    def publish(summary):
        shown.append(summary)
        flag.set()

    poller = ClaudePoller(lambda: dict(cfg), lambda: True, publish, fetch=fetch)
    poller.start()
    try:
        assert flag.wait(3) and shown[-1].status == "ok"
        cfg["url"] = "http://192.168.1.21:8787"
        flag.clear()
        poller.config_changed()
        deadline = time.monotonic() + 3
        while "http://192.168.1.21:8787" not in calls and time.monotonic() < deadline:
            time.sleep(0.01)
        assert "http://192.168.1.21:8787" in calls
    finally:
        poller.stop()
    assert shown[-1] is None


def test_start_twice_runs_one_thread():
    started = []
    h = Harness(enabled=False)
    h.poller._run = lambda: started.append(1)
    h.poller.start()
    h.poller.start()
    time.sleep(0.05)
    assert started == [1]


# --- the status for the web page -------------------------------------------------------------------------------------------------------

def test_the_status_before_anything_happened():
    h = Harness(enabled=False)
    status = h.poller.status()
    assert status == {"polling": "off", "display_open": False, "fetching": False, "result": None, "reason": None, "message": None,
                      "http_status": None, "last_ok": None, "last_attempt": None, "stale": False, "source": None,
                      "source_code": None, "counts": None, "shows": None}


def test_the_status_after_a_good_answer_and_after_a_failure():
    h = Harness(results=[good(working=1)], default=failed("unauthorized", 401))
    h.step()
    status = h.poller.status()
    assert (status["polling"], status["result"], status["last_ok"], status["last_attempt"], status["http_status"]) == (
        "active", "ok", "2026-12-02T10:15:04", "2026-12-02T10:15:04", 200)
    h.run_until(START + 5)
    status = h.poller.status()
    assert (status["result"], status["reason"], status["http_status"], status["shows"]) == ("error", "unauthorized", 401, "offline")
    assert status["last_ok"] == "2026-12-02T10:15:04" and status["last_attempt"] == "2026-12-02T10:15:09"
    assert status["message"] == bridge_model.explain("unauthorized", URL)


def test_the_status_message_for_a_wrong_host_names_the_host_and_port_that_was_sent():
    h = Harness(default=failed("misdirected_host", 421))
    h.step()
    assert "192.168.1.20:8787" in h.poller.status()["message"] and "allowedHosts" in h.poller.status()["message"]


def test_the_status_shows_what_the_tv_would_show_even_when_the_display_is_closed():
    h = Harness(display=False, default=good(working=1))
    h.step()
    assert h.poller.status()["shows"] == "ok" and h.published == []


def test_the_status_holds_no_secret():
    h = Harness(default=failed("unauthorized", 401))
    h.step()
    assert TOKEN not in repr(h.poller.status()) and URL not in repr(h.poller.status())


# --- the test button -------------------------------------------------------------------------------------------------------------------

def test_a_test_fetches_with_the_given_url_and_token_and_reports_the_answer():
    h = Harness(enabled=False)
    result = h.poller.test("http://192.168.1.30:8787", "another-token-value")
    assert h.calls[0][1:4] == ("http://192.168.1.30:8787", "another-token-value", None)
    assert result == {"ok": True, "reason": None, "message": None, "http_status": 200, "source": "ok", "source_code": None,
                      "counts": {"working": 2, "needs_you": 1, "idle": 0, "done": 0, "failed": 0, "stopped": 0}, "elapsed_ms": 0}


def test_a_failed_test_has_a_reason_and_a_fixed_sentence():
    h = Harness(default=failed("misdirected_host", 421))
    result = h.poller.test(URL, TOKEN)
    assert result["ok"] is False and result["reason"] == "misdirected_host" and result["http_status"] == 421
    assert result["message"] == bridge_model.explain("misdirected_host", URL) and result["counts"] is None


def test_a_test_against_a_source_that_is_down_is_ok_but_says_so():
    h = Harness(default=good(source="error", code="command_not_found"))
    result = h.poller.test(URL, TOKEN)
    assert result["ok"] is True and result["source"] == "error" and result["source_code"] == "command_not_found"


def test_a_test_never_touches_the_pollers_own_state_or_the_property():
    h = Harness(enabled=False)
    h.poller.test(URL, TOKEN)
    assert h.published == [] and h.poller.status()["result"] is None and h.poller.status()["polling"] == "off"


def test_a_test_whose_fetch_raises_is_a_bad_response_without_the_token(lines):
    def boom(url, token, etag, abort):
        raise RuntimeError("boom " + token)

    h = Harness()
    h.poller._fetch = boom
    result = h.poller.test(URL, TOKEN)
    assert result["reason"] == "bad_response" and TOKEN not in repr(result) and not any(TOKEN in line for line in lines)


# --- secrecy and logging -----------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("reason", bridge_model.REASONS)
def test_no_failure_puts_the_token_in_a_log_line_a_status_or_the_property(reason, lines):
    h = Harness(default=failed(reason, 429 if reason == "rate_limited" else None, 20 if reason == "rate_limited" else None))
    h.run_until(START + 130)
    for value in (repr(h.poller.status()), repr(h.published), repr(h.poller.test(URL, TOKEN)), repr(h.poller._settings)):
        assert TOKEN not in value
    assert not any(TOKEN in line for line in lines)
    assert all(summary is None or TOKEN not in cs.to_json(summary) for summary in h.published)


def test_a_success_and_a_config_change_log_no_token_either(lines):
    h = Harness()
    h.run_until(START + 12)
    h.change(token="another-token-value", url="http://192.168.1.21:8787")
    h.run_until(START + 24)
    h.change(enabled=False)
    h.run_until(START + 30)
    assert not any(TOKEN in line or "another-token-value" in line for line in lines)


def test_the_urls_in_the_log_are_scheme_host_and_port_only(lines):
    h = Harness(url="http://192.168.1.20:8787", default=failed("unreachable"))
    h.run_until(START + 20)
    text = "\n".join(lines)
    assert "http://192.168.1.20:8787" in text and "/v1/status" not in text


def test_each_distinct_failure_is_logged_once_until_the_bridge_recovers(lines):
    h = Harness(results=[failed("unreachable")] * 4 + [failed("timeout")] * 2 + [good(working=1)], default=good(working=1))
    h.run_until(START + 400)
    warnings = [line for line in lines if "claude bridge" in line and "Retrying" in line]
    assert len(warnings) == 2 and bridge_model.explain("unreachable", URL) in warnings[0] and bridge_model.explain("timeout", URL) in warnings[1]
    assert sum("reachable again" in line for line in lines) == 1


def test_a_problem_that_comes_back_after_a_recovery_is_logged_again(lines):
    h = Harness(results=[failed("unreachable"), good(working=1), failed("unreachable")], default=good(working=1))
    h.run_until(START + 60)
    assert sum("Retrying" in line for line in lines) == 2


def test_the_source_state_is_logged_when_it_changes_not_on_every_poll(lines):
    h = Harness(results=[good(source="error", code="command_timeout")] * 3 + [good(working=1)], default=good(working=1))
    h.run_until(START + 40)
    source_lines = [line for line in lines if "data source is" in line]
    assert len(source_lines) == 2 and "command_timeout" in source_lines[0] and "data source is ok" in source_lines[1]


def test_enabling_is_logged_once_with_the_masked_address(lines):
    h = Harness()
    h.run_until(START + 12)
    enabled = [line for line in lines if "enabled for" in line]
    assert len(enabled) == 1 and "192.168.1.20:8787" in enabled[0] and "every 5 s" in enabled[0]

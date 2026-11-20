from __future__ import annotations

import json

import pytest
import xbmc
import xbmcgui

from resources.lib import ipc, kodi_ui
from resources.lib.kodi_ui import KodiAodPort, KodiUi
from tests.helpers import T


class IpcRecorder:
    """Replaces the ipc functions KodiUi and KodiAodPort use; keeps the published state."""

    def __init__(self):
        self.calls = []
        self.aod_open = False
        self.ringing = None
        self.snooze = None
        self.preview = None
        self.fail = set()

    def _do(self, name, *args):
        self.calls.append((name,) + args)
        if name in self.fail:
            raise RuntimeError("%s failed" % name)

    def publish_ringing(self, info):
        self._do("publish_ringing", info)
        self.ringing = info

    def publish_snooze(self, until):
        self._do("publish_snooze", until)
        self.snooze = until

    def publish_preview(self, cfg):
        self._do("publish_preview", cfg)
        self.preview = cfg

    def is_aod_open(self):
        self._do("is_aod_open")
        return self.aod_open

    def open_aod(self, auto=False):
        self._do("open_aod", auto)

    def send_command(self, cmd):
        self._do("send_command", cmd)

    def notify_config_changed(self):
        self._do("notify_config_changed")

    def names(self):
        return [c[0] for c in self.calls]


@pytest.fixture
def rec(monkeypatch):
    r = IpcRecorder()
    for name in ("publish_ringing", "publish_snooze", "publish_preview", "is_aod_open", "open_aod",
                 "send_command", "notify_config_changed"):
        monkeypatch.setattr(ipc, name, getattr(r, name))
    return r


@pytest.fixture
def dialog(monkeypatch):
    calls = []

    class FakeDialog:
        def notification(self, *args):
            calls.append(args)

    monkeypatch.setattr(xbmcgui, "Dialog", FakeDialog)
    return calls


# --- KodiUi -----------------------------------------------------------------------------------

def test_show_ringing_posts_a_notification_without_sound(rec, dialog):
    KodiUi().show_ringing("Wake up", "a1")
    assert dialog == [("Alarm", "Wake up", xbmcgui.NOTIFICATION_INFO, 5000, False)]


def test_show_ringing_publishes_and_opens_once_when_closed(rec, dialog):
    KodiUi().show_ringing("Wake up", "a1")
    assert rec.ringing == {"label": "Wake up", "alarm_id": "a1"}
    assert rec.calls.count(("open_aod", True)) == 1        # auto=True: the alarm-opened window may yield
    assert rec.names().index("publish_ringing") < rec.names().index("open_aod")


def test_show_ringing_does_not_open_when_the_aod_is_open(rec, dialog):
    rec.aod_open = True
    KodiUi().show_ringing("Wake up", "a1")
    assert "open_aod" not in rec.names()
    assert rec.ringing == {"label": "Wake up", "alarm_id": "a1"}


def test_show_ringing_survives_every_ipc_failure(rec, dialog, monkeypatch):
    errors = []
    monkeypatch.setattr(kodi_ui.log, "error", lambda *a: errors.append(a))
    rec.fail = {"publish_ringing", "is_aod_open", "open_aod"}
    KodiUi().show_ringing("Wake up", "a1")                 # must not raise
    assert dialog                                           # the notification fallback still fires
    assert errors


def test_open_failure_does_not_block_the_notification(rec, dialog, monkeypatch):
    monkeypatch.setattr(kodi_ui.log, "error", lambda *a: None)
    rec.fail = {"open_aod"}
    KodiUi().show_ringing("Wake up", "a1")
    assert rec.ringing == {"label": "Wake up", "alarm_id": "a1"} and dialog


def test_show_idle_clears_ringing_property(rec):
    rec.ringing = {"label": "x", "alarm_id": "a1"}
    KodiUi().show_idle()
    assert rec.ringing is None


def test_show_idle_clears_snooze_property(rec):
    rec.snooze = T(2026, 11, 16, 6, 9)
    KodiUi().show_idle()
    assert rec.snooze is None


def test_show_snoozed_publishes_time_and_clears_ringing(rec):
    rec.ringing = {"label": "x", "alarm_id": "a1"}
    until = T(2026, 11, 16, 6, 9)
    KodiUi().show_snoozed(until)
    assert rec.snooze == until and rec.ringing is None


def test_show_snoozed_and_idle_survive_ipc_failures(rec, monkeypatch):
    monkeypatch.setattr(kodi_ui.log, "error", lambda *a: None)
    rec.fail = {"publish_ringing", "publish_snooze"}
    ui = KodiUi()
    ui.show_snoozed(T(2026, 11, 16, 6, 9))
    ui.show_idle()
    # one failing call must not skip the other: both were attempted each time
    assert rec.names().count("publish_ringing") == 2 and rec.names().count("publish_snooze") == 2


def test_snoozed_and_idle_never_open_a_notification(rec, dialog):
    ui = KodiUi()
    ui.show_snoozed(T(2026, 11, 16, 6, 9))
    ui.show_idle()
    assert dialog == []


def test_failure_logging_is_rate_limited(rec, dialog, monkeypatch):
    errors = []
    monkeypatch.setattr(kodi_ui.log, "error", lambda *a: errors.append(a))
    rec.fail = {"publish_ringing"}
    ui = KodiUi()
    for _ in range(5):
        ui.show_ringing("Wake up", "a1")
    assert len(errors) == 1


def test_wake_screen_runs_the_wakeup_builtin(monkeypatch):
    builtins = []
    monkeypatch.setattr(xbmc, "executebuiltin", lambda b, *a, **k: builtins.append(b))
    KodiUi(cec_enabled=lambda: False).wake_screen()
    assert builtins == ["WakeUp"]


def test_notify_shows_a_warning_notification(dialog):
    KodiUi().notify("Missed alarm")
    assert dialog == [("Alarm Clock", "Missed alarm", xbmcgui.NOTIFICATION_WARNING, 5000)]


# --- KodiAodPort ------------------------------------------------------------------------------

def test_aod_port_forwards_to_ipc(rec):
    port = KodiAodPort()
    port.open()
    port.close()
    port.config_changed()
    assert rec.calls == [("is_aod_open",), ("open_aod", False), ("send_command", "close_aod"),
                         ("notify_config_changed",)]


def test_open_does_not_stack_a_second_window(rec):
    rec.aod_open = True
    KodiAodPort().open()
    assert "open_aod" not in rec.names()


def test_preview_publishes_then_notifies(rec):
    cfg = {"mode": "analog", "analog": {"face": "classic"}}
    KodiAodPort().preview(cfg)
    assert rec.preview == cfg
    assert rec.names() == ["publish_preview", "notify_config_changed"]


def test_preview_none_clears_and_notifies(rec):
    rec.preview = {"mode": "analog"}
    KodiAodPort().preview(None)
    assert rec.preview is None
    assert rec.names() == ["publish_preview", "notify_config_changed"]


class PortClock:
    def __init__(self):
        self.value = 1000.0

    def __call__(self):
        return self.value


def test_an_identical_preview_refresh_republishes_without_notifying(rec):
    clock = PortClock()
    port = KodiAodPort(now=clock)
    cfg = {"mode": "analog", "analog": {"face": "classic"}}
    port.preview(cfg)
    assert rec.names() == ["publish_preview", "notify_config_changed"]
    del rec.calls[:]
    clock.value += 30                                           # the web editor's refresh
    port.preview({"analog": {"face": "classic"}, "mode": "analog"})    # same content, other key order
    assert rec.names() == ["publish_preview"]                  # the expiry stamp is renewed, the window is not told
    assert rec.preview == {"analog": {"face": "classic"}, "mode": "analog"}
    clock.value += 30
    port.preview(cfg)
    assert rec.names() == ["publish_preview", "publish_preview"]


def test_a_changed_or_cleared_preview_still_notifies(rec):
    clock = PortClock()
    port = KodiAodPort(now=clock)
    port.preview({"mode": "analog"})
    del rec.calls[:]
    port.preview({"mode": "digital"})
    assert rec.names() == ["publish_preview", "notify_config_changed"]
    del rec.calls[:]
    port.preview(None)
    assert rec.names() == ["publish_preview", "notify_config_changed"]
    del rec.calls[:]
    port.preview({"mode": "digital"})                           # after a clear, even the old payload notifies again
    assert rec.names() == ["publish_preview", "notify_config_changed"]


def test_a_refresh_after_the_preview_could_have_lapsed_notifies_again(rec):
    clock = PortClock()
    port = KodiAodPort(now=clock)
    port.preview({"mode": "analog"})
    del rec.calls[:]
    clock.value += ipc.PREVIEW_TTL_SECONDS - 1
    port.preview({"mode": "analog"})
    assert rec.names() == ["publish_preview"]
    del rec.calls[:]
    clock.value += ipc.PREVIEW_TTL_SECONDS + 1                  # a gap longer than the lifetime: the window dropped it
    port.preview({"mode": "analog"})
    assert rec.names() == ["publish_preview", "notify_config_changed"]


def test_a_failed_publish_or_announce_is_retried_with_a_notification(rec, monkeypatch):
    monkeypatch.setattr(kodi_ui.log, "error", lambda *a: None)
    port = KodiAodPort(now=PortClock())
    rec.fail = {"notify_config_changed"}
    port.preview({"mode": "analog"})
    rec.fail = set()
    del rec.calls[:]
    port.preview({"mode": "analog"})                            # the window was never told: this one must tell it
    assert rec.names() == ["publish_preview", "notify_config_changed"]
    rec.fail = {"publish_preview"}
    port.preview({"mode": "analog"})
    rec.fail = set()
    del rec.calls[:]
    port.preview({"mode": "analog"})
    assert rec.names() == ["publish_preview", "notify_config_changed"]


def test_two_threads_previewing_alternately_never_leave_the_window_stale(rec, monkeypatch):
    import threading
    import time as time_module
    payloads = [{"mode": "analog"}, {"mode": "digital"}]
    real_publish = rec.publish_preview

    def slow_publish(cfg):
        real_publish(cfg)
        time_module.sleep(0.0005)                 # a window for the other thread to interleave without the lock

    monkeypatch.setattr(ipc, "publish_preview", slow_publish)
    port = KodiAodPort(now=PortClock())
    errors = []

    def worker(index):
        try:
            for _ in range(60):
                port.preview(payloads[index])
        except Exception as exc:                  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(i,)) for i in (0, 1)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    assert errors == [] and not any(t.is_alive() for t in threads)
    published = [c for c in rec.calls if c[0] == "publish_preview"]
    assert len(published) == 120
    for i, call in enumerate(rec.calls):
        if call[0] != "publish_preview":
            continue
        previous = [c for c in rec.calls[:i] if c[0] == "publish_preview"]
        changed = not previous or previous[-1][1] != call[1]
        followed = i + 1 < len(rec.calls) and rec.calls[i + 1][0] == "notify_config_changed"
        assert followed == changed, (i, call)     # every change is announced right after its own publish, nothing else is
    assert rec.preview == published[-1][1]        # the window shows the last payload that was published


def test_preview_refresh_on_the_real_clock_default_is_safe(rec):
    port = KodiAodPort()
    port.preview({"mode": "analog"})
    port.preview({"mode": "analog"})
    assert rec.names() == ["publish_preview", "notify_config_changed", "publish_preview"]


def test_aod_port_never_raises(rec, monkeypatch):
    monkeypatch.setattr(kodi_ui.log, "error", lambda *a: None)
    rec.fail = {"is_aod_open", "open_aod", "send_command", "publish_preview", "notify_config_changed"}
    port = KodiAodPort()
    port.open()
    port.close()
    port.preview({"mode": "analog"})
    port.preview(None)
    port.config_changed()


def test_oversize_preview_is_refused_and_not_published(rec, monkeypatch):
    errors = []
    monkeypatch.setattr(kodi_ui.log, "error", lambda *a: errors.append(a))
    KodiAodPort().preview({"custom": {"layers": ["x" * (ipc.MAX_PREVIEW_BYTES + 1)]}})
    assert rec.preview is None and "publish_preview" not in rec.names()
    assert errors


def test_unserialisable_preview_is_refused(rec, monkeypatch):
    monkeypatch.setattr(kodi_ui.log, "error", lambda *a: None)
    KodiAodPort().preview({"mode": object()})
    assert "publish_preview" not in rec.names()


def test_non_dict_preview_is_refused(rec, monkeypatch):
    monkeypatch.setattr(kodi_ui.log, "error", lambda *a: None)
    KodiAodPort().preview(["not", "a", "dict"])  # type: ignore[arg-type]
    assert "publish_preview" not in rec.names()


def test_preview_json_round_trips_through_the_real_property(monkeypatch):
    """With the real ipc and a dict-backed Window the property holds JSON the window can read back."""
    store = {}

    class W:
        def __init__(self, i=0):
            pass

        def setProperty(self, k, v):
            store[k] = v

        def getProperty(self, k):
            return store.get(k, "")

        def clearProperty(self, k):
            store.pop(k, None)

    monkeypatch.setattr(xbmcgui, "Window", W)
    monkeypatch.setattr(xbmc, "executebuiltin", lambda *a, **k: None)
    KodiAodPort().preview({"mode": "analog"})
    assert json.loads(store[ipc.PROP_PREVIEW])["aod"] == {"mode": "analog"}
    assert ipc.read_preview() == {"mode": "analog"}
    KodiAodPort().preview(None)
    assert ipc.read_preview() is None

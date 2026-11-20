#!/usr/bin/env python3
"""Run the real web server (REST API, uploads, static web UI) on this machine with no Kodi.

    ../.venv/bin/python tools/dev_server.py [--seed] [--host 127.0.0.1] [--port 8099] [--password dev]

Everything the device runs is real: `ApiServer`, `register_routes`, `register_upload_routes`, `ConfigStore`, `AlarmEngine`,
`Sounds`, `Media`. Only the Kodi side is fake: `FakeKodi` (tests/fakes.py) stands in for the player and a recording
`AodPort` stands in for the AOD window and an in-memory `MemorySettings` for the add-on settings (`/api/music`). Its calls (preview / open / close / config_changed) are printed and appended to
`aod-calls.log` in the temp data directory, whose path is printed at start. The data directory is deleted on exit.

`--seed` adds two sample alarms and one uploaded image. Port 0 picks a free port. Ctrl-C stops the server cleanly.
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

ADDON_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ADDON_DIR)
sys.path.insert(0, os.path.join(ADDON_DIR, "tests"))     # tests/fakes.py (and its `resources` imports)

import xbmc  # noqa: E402  (the Kodistubs package: dev environment only)

from resources.lib import config as config_module  # noqa: E402
from resources.lib.api import ApiDeps, register_routes  # noqa: E402
from resources.lib.api_uploads import register_upload_routes  # noqa: E402
from resources.lib.config import ConfigStore  # noqa: E402
from resources.lib.engine import AlarmEngine  # noqa: E402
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
    router = Router()
    # the add-on settings (music options) live in memory: the same defaults as settings.xml, lost on exit
    register_routes(router, ApiDeps(store, engine, aod, playback.reader(), settings=MemorySettings()))
    register_upload_routes(router, sounds, media)
    server = ApiServer(host=args.host, port=args.port, password=args.password, web_root=WEB_ROOT,
                       builtin_root=BUILTIN_ROOT, router=router)
    return server, engine, aod


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Run the alarm clock web UI against a fake Kodi.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8099, help="0 picks a free port")
    parser.add_argument("--password", default="dev")
    parser.add_argument("--seed", action="store_true", help="add two sample alarms and one uploaded image")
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

        def tick_loop() -> None:
            while not stop.wait(1.0):
                engine.tick()

        ticker = threading.Thread(target=tick_loop, name="dev-engine-tick", daemon=True)
        ticker.start()
        shown = "127.0.0.1" if args.host in ("0.0.0.0", "::") else args.host
        say("Alarm clock web UI:  http://%s:%d/   (password: %s)" % (shown, server.port, args.password))
        say("Data directory:      %s   (deleted on exit)" % data_dir)
        say("Display calls log:   %s" % aod.log_path)
        say("Press Ctrl-C to stop.")
        while not stop.wait(0.5):
            pass
    except KeyboardInterrupt:
        say("Stopping...")
    finally:
        stop.set()
        if server is not None:
            server.stop()
        if ticker is not None:
            ticker.join(3)
        shutil.rmtree(data_dir, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())

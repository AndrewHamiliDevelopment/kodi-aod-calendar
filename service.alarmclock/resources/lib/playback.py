"""The single choke point for every player and volume call in the add-on.

Only this module may touch xbmc.Player, the Player.* / Application.* JSON-RPC methods or
playSFX (enforced by tests/test_choke_point.py). Every state-changing entry point is gated on
a reason of "scheduled" or "test", checked before the Kodi port is touched.
"""
from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass
from typing import Callable, Optional

try:  # typing.Protocol exists from Python 3.8
    from typing import Protocol
except ImportError:  # pragma: no cover
    Protocol = object  # type: ignore

import xbmc

from resources.lib import log

ALLOWED_REASONS = frozenset({"scheduled", "test"})
STREAM_PREFIXES = ("pvr://", "http://", "https://", "rtsp://", "rtmp://", "udp://",
                   "rtp://", "mms://")
WAIT_POLL_SECONDS = 0.2
WAIT_MAX_SECONDS = 10.0


class PlaybackReasonError(ValueError):
    """A gated playback call was made without a valid reason."""


class KodiRpcError(Exception):
    """Kodi answered a JSON-RPC call with an error."""


class KodiPort(Protocol):
    def rpc(self, method: str, params: dict | None = None) -> dict: ...

    def play_file(self, path: str) -> bool: ...

    def play_sfx(self, path: str) -> None: ...

    def set_ended_callback(self, callback: Callable[[], None]) -> None: ...


class _EndedPlayer(xbmc.Player):
    """Reports natural end and errors, but not a manual stop."""

    def __init__(self):
        xbmc.Player.__init__(self)
        self.callback: Optional[Callable[[], None]] = None

    def _notify(self) -> None:
        callback = self.callback
        if callback is None:
            return
        try:
            callback()
        except Exception as exc:  # a callback bug must not break Kodi's player thread
            log.error("playback-ended callback failed: %r", exc)

    def onPlayBackEnded(self):
        self._notify()

    def onPlayBackError(self):
        self._notify()


class RealKodi:
    """Thin adapter over the xbmc module (not unit-testable without a device)."""

    def __init__(self):
        self._player = _EndedPlayer()
        self._request_id = 0

    def rpc(self, method: str, params: dict | None = None) -> dict:
        self._request_id += 1
        request = {"jsonrpc": "2.0", "id": self._request_id, "method": method}
        if params:
            request["params"] = params
        reply = json.loads(xbmc.executeJSONRPC(json.dumps(request)))
        if "error" in reply:
            raise KodiRpcError("%s: %s" % (method, reply["error"]))
        return reply

    def play_file(self, path: str) -> bool:
        self._player.play(path)
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            if self._player.isPlaying():
                return True
            time.sleep(0.1)
        return bool(self._player.isPlaying())

    def play_sfx(self, path: str) -> None:
        xbmc.playSFX(path)

    def set_ended_callback(self, callback: Callable[[], None]) -> None:
        self._player.callback = callback


@dataclass(frozen=True)
class VolumeRamp:
    start: int
    end: int
    ramp_seconds: int


@dataclass(frozen=True)
class Snapshot:
    media_type: Optional[str]
    file: Optional[str]
    position_s: float
    paused: bool
    playlist_id: Optional[int]
    playlist_position: Optional[int]
    volume: int
    muted: bool

    @property
    def has_media(self) -> bool:
        return self.file is not None


def _check_reason(reason) -> None:
    if not isinstance(reason, str) or reason not in ALLOWED_REASONS:
        raise PlaybackReasonError("playback call needs reason 'scheduled' or 'test', got %r" % (reason,))


def _result(reply: dict):
    return reply.get("result")


class PlaybackReader:
    """Read-only view of the player: the only class the AOD window and web server may import."""

    def __init__(self, kodi: KodiPort | None = None):
        self._kodi = kodi if kodi is not None else RealKodi()
        self._lock = threading.RLock()

    def _active_players(self) -> list:
        return _result(self._kodi.rpc("Player.GetActivePlayers")) or []

    def is_playing(self) -> bool:
        with self._lock:
            return bool(self._active_players())

    def snapshot(self) -> Snapshot:
        with self._lock:
            app = _result(self._kodi.rpc("Application.GetProperties",
                                         {"properties": ["volume", "muted"]}))
            volume, muted = int(app["volume"]), bool(app["muted"])
            players = self._active_players()
            if not players:
                return Snapshot(None, None, 0.0, False, None, None, volume, muted)
            player = players[0]
            pid = player["playerid"]
            props = _result(self._kodi.rpc("Player.GetProperties", {
                "playerid": pid, "properties": ["time", "speed", "position", "playlistid"]}))
            item = _result(self._kodi.rpc("Player.GetItem", {"playerid": pid, "properties": ["file"]}))
            t = props["time"]
            position_s = round(t["hours"] * 3600 + t["minutes"] * 60 + t["seconds"]
                               + t["milliseconds"] / 1000, 3)
            playlist_id = props.get("playlistid", -1)
            playlist_position = props.get("position", -1)
            return Snapshot(
                media_type=player["type"],
                file=(item.get("item") or {}).get("file") or None,
                position_s=position_s,
                paused=props["speed"] == 0,
                playlist_id=None if playlist_id == -1 else playlist_id,
                playlist_position=None if playlist_position == -1 else playlist_position,
                volume=volume,
                muted=muted,
            )


class Playback(PlaybackReader):
    def __init__(self, kodi: KodiPort | None = None, clock: Callable[[], float] = time.monotonic):
        super().__init__(kodi)
        self._clock = clock

    # --- gated entry points ---------------------------------------------------------

    def take_over(self, *, reason: str, sound_path: str, fallback_path: str, ramp: VolumeRamp,
                  override_mute: bool) -> bool:
        _check_reason(reason)
        with self._lock:
            self._stop_all_players()
            started = self._kodi.play_file(sound_path)
            if not started:
                log.warning("alarm sound %s failed to start, trying fallback", sound_path)
                started = self._kodi.play_file(fallback_path)
            if not started:
                return False
            self._try_rpc("Application.SetVolume", {"volume": ramp.start})
            return True

    def stop_alarm_sound(self, *, reason: str) -> None:
        _check_reason(reason)
        with self._lock:
            self._stop_all_players()

    def restore(self, snap: Snapshot, *, reason: str, resume_media: bool, restore_volume: bool,
                restore_mute: bool) -> None:
        _check_reason(reason)
        with self._lock:
            if resume_media and snap.has_media:
                self._resume_media(snap)
            if restore_volume:
                self._try_rpc("Application.SetVolume", {"volume": snap.volume})
            if restore_mute:
                self._try_rpc("Application.SetMute", {"mute": snap.muted})

    # --- internals ------------------------------------------------------------------

    def _try_rpc(self, method: str, params: dict | None = None) -> Optional[dict]:
        """Call Kodi; a failure is logged and swallowed (None) so callers can carry on."""
        try:
            return self._kodi.rpc(method, params)
        except KodiRpcError as exc:
            log.warning("%s failed: %s", method, exc)
            return None

    def _stop_all_players(self) -> None:
        try:
            players = self._active_players()
        except KodiRpcError as exc:
            log.warning("Player.GetActivePlayers failed: %s", exc)
            return
        for player in players:
            self._try_rpc("Player.Stop", {"playerid": player["playerid"]})

    def _wait_for_player(self) -> Optional[int]:
        polls = int(WAIT_MAX_SECONDS / WAIT_POLL_SECONDS)
        for i in range(polls):
            try:
                players = self._active_players()
            except KodiRpcError as exc:
                log.warning("Player.GetActivePlayers failed: %s", exc)
                return None
            if players:
                return players[0]["playerid"]
            if i < polls - 1:
                time.sleep(WAIT_POLL_SECONDS)
        return None

    def _playlist_still_holds(self, snap: Snapshot) -> bool:
        """True when the playlist still has the snapshot's file at the snapshot's position."""
        if snap.playlist_position is None or snap.playlist_id is None:
            return False
        reply = self._try_rpc("Playlist.GetItems",
                              {"playlistid": snap.playlist_id, "properties": ["file"]})
        items = ((reply or {}).get("result") or {}).get("items") or []
        if not 0 <= snap.playlist_position < len(items):
            return False
        return (items[snap.playlist_position] or {}).get("file") == snap.file

    def _resume_media(self, snap: Snapshot) -> None:
        if self._playlist_still_holds(snap):
            item = {"playlistid": snap.playlist_id, "position": snap.playlist_position}
        else:
            item = {"file": snap.file}
        if self._try_rpc("Player.Open", {"item": item}) is None:
            return
        playerid = self._wait_for_player()
        if playerid is None:
            log.warning("no player became active while resuming %s", snap.file)
            return
        if not snap.file.startswith(STREAM_PREFIXES):
            total_ms = int(round(snap.position_s * 1000))
            seconds, ms = divmod(total_ms, 1000)
            minutes, seconds = divmod(seconds, 60)
            hours, minutes = divmod(minutes, 60)
            self._try_rpc("Player.Seek", {"playerid": playerid, "value": {"time": {
                "hours": hours, "minutes": minutes, "seconds": seconds, "milliseconds": ms}}})
        if snap.paused:
            self._try_rpc("Player.PlayPause", {"playerid": playerid, "play": False})

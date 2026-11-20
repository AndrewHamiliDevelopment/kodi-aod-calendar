"""The single choke point for every player and volume call in the add-on.

Only this module may touch xbmc.Player, the Player.* / Application.* JSON-RPC methods or
playSFX (enforced by tests/test_choke_point.py). Every state-changing entry point is gated on
a reason of "scheduled" or "test", checked before the Kodi port is touched.

The read-only side (`PlaybackReader`) also owns the player's info labels (what plays: title, artist, album,
cover art), so the AOD music band never reads the player anywhere else:
 * `playing_kind()` is "audio" only when every active player is audio, "video" for anything else that is
   active (video, pictures, an unknown type: the AOD yields, the safe direction) and None when nothing plays;
 * `now_playing()` reads four info labels, which is far cheaper than a Player.GetItem round trip.
"""
from __future__ import annotations

import json
import os
import threading
import time
import unicodedata
from dataclasses import dataclass
from typing import Callable, Optional

try:  # typing.Protocol exists from Python 3.8
    from typing import Protocol
except ImportError:  # pragma: no cover
    Protocol = object  # type: ignore

import xbmc

from resources.lib import log

ALLOWED_REASONS = frozenset({"scheduled", "test"})
RECOVERY_REASON = "recovery"  # undoing what an interrupted alarm left behind (after a crash or kill) at service start
# the reasons `restore` and `stop_alarm_sound` accept; `take_over` never takes "recovery": nothing may start a sound
# or touch the volume upwards on behalf of a recovery
RESTORE_REASONS = ALLOWED_REASONS | {RECOVERY_REASON}
STREAM_PREFIXES = ("pvr://", "http://", "https://", "rtsp://", "rtmp://", "udp://",
                   "rtp://", "mms://")
WAIT_POLL_SECONDS = 0.2
WAIT_MAX_SECONDS = 10.0
RESTORE_RETRIES = 3  # re-applications of volume/mute when the read-back does not match
RESTORE_RETRY_SECONDS = 0.3
SFX_REPEAT_SECONDS = 10.5  # playSFX plays a short clip once; repeat it a little after it ends
QUICK_END_SECONDS = 0.3  # a sound that ends sooner than this after starting failed (a short sound ending is fine)
QUICK_END_LIMIT = 3  # consecutive failed endings (errors, or ends within QUICK_END_SECONDS) before falling back a stage
# A broken-but-openable sound can report isPlaying and end a little later than QUICK_END_SECONDS (drain or callback
# delay), so it never counts as a quick end and would loop silently forever. Rate guard: more than RATE_MAX_RESTARTS
# endings inside RATE_WINDOW_SECONDS with an average play time under RATE_MIN_AVERAGE_SECONDS falls back one stage. A
# legitimately short sound (a 1.5 s beep: about 40 restarts a minute) plays longer than that on average and is left alone.
RATE_WINDOW_SECONDS = 60.0
RATE_MAX_RESTARTS = 20
RATE_MIN_AVERAGE_SECONDS = 1.0
STALE_EVENT_SECONDS = 3.0  # how long a failed start may still produce a stale error event

STAGE_CUSTOM, STAGE_DEFAULT, STAGE_SFX = "custom", "default", "sfx"
_STAGES = (STAGE_CUSTOM, STAGE_DEFAULT, STAGE_SFX)


class PlaybackReasonError(ValueError):
    """A gated playback call was made without a valid reason."""


class KodiRpcError(Exception):
    """Kodi answered a JSON-RPC call with an error."""


class KodiPort(Protocol):
    def rpc(self, method: str, params: dict | None = None) -> dict: ...

    def play_file(self, path: str) -> bool: ...

    def play_sfx(self, path: str) -> None:
        """Start a short sound; raises KodiRpcError when it cannot be started."""

    def stop_sfx(self) -> None: ...

    def set_ended_callback(self, callback: Callable[[bool], None]) -> None:
        """`callback(error)` runs when the playing sound ended: error is True for a playback error, False for an end."""

    def info_label(self, label: str) -> str:
        """Kodi's text for an info label (xbmc.getInfoLabel); "" when it has none. Read-only."""


class _EndedPlayer(xbmc.Player):
    """Reports natural end and errors, but not a manual stop."""

    def __init__(self):
        xbmc.Player.__init__(self)
        self.callback: Optional[Callable[[bool], None]] = None

    def _notify(self, error: bool) -> None:
        callback = self.callback
        if callback is None:
            return
        try:
            callback(error)
        except Exception as exc:  # a callback bug must not break Kodi's player thread
            log.error("playback-ended callback failed: %r", exc)

    def onPlayBackEnded(self):
        self._notify(False)

    def onPlayBackError(self):
        self._notify(True)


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
        if not os.path.isfile(path):
            raise KodiRpcError("sfx file not found: %s" % path)
        try:
            xbmc.playSFX(path)
        except Exception as exc:
            raise KodiRpcError("playSFX failed for %s: %r" % (path, exc))

    def stop_sfx(self) -> None:
        try:
            xbmc.stopSFX()
        except Exception as exc:
            log.warning("stopSFX failed: %r", exc)

    def set_ended_callback(self, callback: Callable[[bool], None]) -> None:
        self._player.callback = callback

    def info_label(self, label: str) -> str:
        return xbmc.getInfoLabel(label)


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


@dataclass(frozen=True)
class NowPlaying:
    """What the audio player is playing, as plain text. Empty strings mean unknown; `art` is a Kodi image path."""
    title: str
    artist: str
    album: str
    art: str


TEXT_MAX = 120      # longest title, artist or album kept
ART_MAX = 2048      # longest cover path kept


def _clean_text(value) -> str:
    """A label as one line of printable text: not a string -> "". Control characters (tabs and line breaks too) and
    Unicode separators (no-break and ideographic spaces, line and paragraph separators) become a space, format
    characters (zero-width, right-to-left overrides) and other unprintables are dropped, runs of spaces collapse,
    then it is stripped and clipped to TEXT_MAX."""
    if not isinstance(value, str):
        return ""
    out = []
    for ch in value:
        category = unicodedata.category(ch)
        if category in ("Cc", "Zs", "Zl", "Zp"):
            out.append(" ")
        elif ch.isprintable():
            out.append(ch)
    text = " ".join("".join(out).split())
    return text[:TEXT_MAX].rstrip()


def _clean_art(value) -> str:
    """A plausible Kodi image path: a non-empty string of at most ART_MAX characters without control characters.

    Also refused: a skin default icon (basename starting with "Default", which Kodi's cover label returns when a
    track has no art), a skin XML file, and anything with `$`, `[` or `]` (setImage would parse it as info-label
    syntax)."""
    if not isinstance(value, str):
        return ""
    path = value.strip()
    if not path or len(path) > ART_MAX or any(unicodedata.category(ch) == "Cc" for ch in path):
        return ""
    if any(ch in path for ch in "$[]"):
        return ""
    name = path.rstrip("/\\").replace("\\", "/").rsplit("/", 1)[-1].lower()
    if name.startswith("default") or name.endswith(".xml"):
        return ""
    return path


def _kind_of(players: list) -> Optional[str]:
    """None without players, "audio" when every player is audio, else "video" (also pictures and odd types)."""
    if not players:
        return None
    for player in players:
        kind = player.get("type") if isinstance(player, dict) else None
        if kind != "audio":
            return "video"
    return "audio"


def _check_reason(reason, allowed=ALLOWED_REASONS) -> None:
    if not isinstance(reason, str) or reason not in allowed:
        raise PlaybackReasonError("playback call needs reason %s, got %r"
                                  % (" or ".join(repr(r) for r in sorted(allowed)), reason))


def _result(reply: dict):
    return reply.get("result")


class PlaybackReader:
    """Read-only view of the player: the only class the AOD window and web server may import."""

    def __init__(self, kodi: KodiPort | None = None, lock=None):  # `lock`: share the owner's RLock
        self._kodi = kodi if kodi is not None else RealKodi()
        self._lock = lock if lock is not None else threading.RLock()

    def _active_players(self) -> list:
        return _result(self._kodi.rpc("Player.GetActivePlayers")) or []

    def is_playing(self) -> bool:
        with self._lock:
            return bool(self._active_players())

    def playing_kind(self) -> Optional[str]:
        """"audio", "video" or None (nothing plays). Like `is_playing`, a failing player read raises."""
        with self._lock:
            return _kind_of(self._active_players())

    def now_playing(self) -> Optional[NowPlaying]:
        """The playing track's text and cover, only while audio plays; None otherwise. Never raises."""
        try:
            with self._lock:
                if self.playing_kind() != "audio":
                    return None
                title = _clean_text(self._kodi.info_label("MusicPlayer.Title"))
                artist = _clean_text(self._kodi.info_label("MusicPlayer.Artist"))
                album = _clean_text(self._kodi.info_label("MusicPlayer.Album"))
                art = _clean_art(self._kodi.info_label("Player.Art(thumb)"))
                if not art:
                    art = _clean_art(self._kodi.info_label("MusicPlayer.Cover"))
            if not (title or artist or album or art):
                return None
            return NowPlaying(title, artist, album, art)
        except Exception as exc:  # noqa: BLE001  (a label read must never take the AOD tick down)
            log.debug("now-playing read failed: %r", exc)
            return None

    def snapshot(self) -> Snapshot:
        """Volume and mute (a failure to read them raises), plus what plays as best effort: when the media cannot be
        read (a pictures player, a failing Player.GetProperties or GetItem) the snapshot still carries the volume and
        mute and simply has no media to resume."""
        with self._lock:
            app = _result(self._kodi.rpc("Application.GetProperties",
                                         {"properties": ["volume", "muted"]}))
            volume, muted = int(app["volume"]), bool(app["muted"])
            try:
                return self._read_media(volume, muted)
            except Exception as exc:  # noqa: BLE001  (the volume is what must not be lost)
                log.warning("cannot read the playing media, snapshot keeps volume and mute only: %r", exc)
                return Snapshot(None, None, 0.0, False, None, None, volume, muted)

    def _read_media(self, volume: int, muted: bool) -> Snapshot:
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
        self._expected_stale = 0  # error events still due from starts that failed
        self._last_failed_play = 0.0
        self._reset_alarm()
        self._kodi.set_ended_callback(self.on_playback_ended)

    def reader(self) -> PlaybackReader:
        """A read-only view over the same Kodi port and lock: what the web API gets instead of this object, so it
        cannot reach take_over, restore or stop_alarm_sound (a plain PlaybackReader has no such methods at all)."""
        return PlaybackReader(self._kodi, self._lock)

    def _reset_alarm(self) -> None:
        self._active = False
        self._stage = STAGE_CUSTOM
        self._sound_path = ""
        self._fallback_path = ""
        self._sfx_used = False
        self._ramp: Optional[VolumeRamp] = None
        self._ramp_started = 0.0
        self._last_volume: Optional[int] = None
        self._last_start = 0.0
        self._last_sfx = 0.0
        self._quick_ends = 0
        self._ends: list = []  # (clock, play time) of the recent endings, for the rate guard
        self._replaying = False

    # --- gated entry points ---------------------------------------------------------

    def take_over(self, *, reason: str, sound_path: str, fallback_path: str, ramp: VolumeRamp,
                  override_mute: bool) -> bool:
        _check_reason(reason)
        with self._lock:
            self._silence_alarm()
            before = self._read_volume_mute()
            self._stop_all_players()
            self._sound_path, self._fallback_path = sound_path, fallback_path
            self._ramp_started = self._clock()
            # volume and mute first: the alarm must never be audible at the old level
            if override_mute:
                self._try_rpc("Application.SetMute", {"mute": False})
            first_volume = ramp.end if ramp.ramp_seconds == 0 else ramp.start
            self._try_rpc("Application.SetVolume", {"volume": first_volume})
            if not self._start_from(STAGE_CUSTOM):
                self._reset_alarm()
                self._revert_volume_mute(before, override_mute, first_volume)
                return False
            self._active = True
            if ramp.ramp_seconds != 0:
                self._ramp = ramp
                self._last_volume = ramp.start
            return True

    def stop_alarm_sound(self, *, reason: str) -> None:
        _check_reason(reason, RESTORE_REASONS)
        with self._lock:
            self._silence_alarm()
            self._stop_all_players()

    def stop_if_playing(self, paths, *, reason: str) -> bool:
        """Stop the active player only if it plays one of `paths` (the add-on's own alarm sounds); anything else
        the user may be playing is left alone. True when a player was stopped. Never raises on a Kodi failure."""
        _check_reason(reason, RESTORE_REASONS)
        wanted = {os.path.normpath(p) for p in paths if isinstance(p, str) and p}
        with self._lock:
            self._silence_alarm()
            try:
                players = self._active_players()
            except KodiRpcError as exc:
                log.warning("Player.GetActivePlayers failed: %s", exc)
                return False
            if not players:
                return False
            player_id = players[0]["playerid"]
            reply = self._try_rpc("Player.GetItem", {"playerid": player_id, "properties": ["file"]})
            item = ((reply or {}).get("result") or {}).get("item") or {}
            playing = item.get("file")
            if not isinstance(playing, str) or os.path.normpath(playing) not in wanted:
                return False
            return self._try_rpc("Player.Stop", {"playerid": player_id}) is not None

    def tick(self) -> None:
        """Once per second: advance the volume ramp and repeat the sfx fallback sound."""
        with self._lock:
            if not self._active:
                return
            self._tick_ramp()
            if self._stage == STAGE_SFX and self._clock() - self._last_sfx >= SFX_REPEAT_SECONDS:
                if self._other_media_playing():
                    # the sfx plays over whatever else is playing: with the user's own media active, do not mix
                    # a fallback alarm sound into it, end this sound stage instead (the ring itself carries on)
                    log.warning("alarm sfx fallback not repeated: other media is playing")
                    self._silence_alarm()
                    return
                self._start_sfx()

    def on_playback_ended(self, error: bool = False) -> None:
        """Kodi's player callback: the alarm sound ended (or errored), so play it again.

        Only an error, or an ending within QUICK_END_SECONDS of the start, counts towards the fallback: a short custom
        sound (a 1.5 s beep) that ends naturally just loops, forever if need be."""
        with self._lock:
            if not self._active or self._stage == STAGE_SFX or self._replaying:
                return
            if self._expected_stale and self._clock() - self._last_failed_play > STALE_EVENT_SECONDS:
                self._expected_stale = 0
            if self._expected_stale > 0:
                self._expected_stale -= 1
                log.debug("ignoring a stale player event from a failed start")
                return
            now = self._clock()
            played = now - self._last_start
            self._ends = [(t, d) for t, d in self._ends if now - t <= RATE_WINDOW_SECONDS] + [(now, played)]
            if error or played < QUICK_END_SECONDS:
                self._quick_ends += 1
            else:
                self._quick_ends = 0
            stage = self._stage
            if self._quick_ends >= QUICK_END_LIMIT:
                stage = _STAGES[_STAGES.index(stage) + 1]
                log.warning("alarm sound keeps ending at once, falling back to %s", stage)
            elif (len(self._ends) > RATE_MAX_RESTARTS
                  and sum(d for _, d in self._ends) / len(self._ends) < RATE_MIN_AVERAGE_SECONDS):
                stage = _STAGES[_STAGES.index(stage) + 1]
                log.warning("alarm sound restarted %d times within %d s with an average play time under %.0f s, "
                            "falling back to %s", len(self._ends), int(RATE_WINDOW_SECONDS), RATE_MIN_AVERAGE_SECONDS, stage)
            if stage != self._stage:
                self._ends = []
            self._replaying = True
            try:
                self._start_from(stage)
            finally:
                self._replaying = False

    def restore(self, snap: Snapshot, *, reason: str, resume_media: bool, restore_volume: bool,
                restore_mute: bool) -> None:
        _check_reason(reason, RESTORE_REASONS)
        with self._lock:
            log.info("restore: snapshot volume=%s muted=%s restore_volume=%s restore_mute=%s "
                     "resume_media=%s", snap.volume, snap.muted, restore_volume, restore_mute,
                     resume_media and snap.has_media)
            # volume and mute first so resumed media never plays at the alarm's level
            self._apply_volume_mute(snap, restore_volume, restore_mute)
            if resume_media and snap.has_media:
                self._resume_media(snap)
            if restore_volume or restore_mute:
                self._verify_volume_mute(snap, restore_volume, restore_mute)

    def _apply_volume_mute(self, snap: Snapshot, volume: bool, mute: bool) -> None:
        if volume:
            self._try_rpc("Application.SetVolume", {"volume": snap.volume})
        if mute:
            self._try_rpc("Application.SetMute", {"mute": snap.muted})

    def _verify_volume_mute(self, snap: Snapshot, volume: bool, mute: bool) -> None:
        """Read back volume/mute and re-apply what Kodi did not take (it can ignore a call while
        a stream is starting). At most RESTORE_RETRIES retries; never raises."""
        for attempt in range(RESTORE_RETRIES + 1):
            got = self._read_volume_mute()
            wanted = (snap.volume if volume else None, snap.muted if mute else None)
            if got is None:
                log.warning("restore: could not read volume/mute to verify")
                return
            bad_volume = volume and got[0] != snap.volume
            bad_mute = mute and got[1] != snap.muted
            log.info("restore verify %d: wanted volume=%s muted=%s got volume=%s muted=%s",
                     attempt, wanted[0], wanted[1], got[0], got[1])
            if not (bad_volume or bad_mute):
                return
            if attempt == RESTORE_RETRIES:
                log.warning("restore: volume/mute still wrong after %d retries (wanted volume=%s "
                            "muted=%s, got volume=%s muted=%s)", RESTORE_RETRIES, wanted[0],
                            wanted[1], got[0], got[1])
                return
            log.info("restore retry %d: re-applying volume=%s mute=%s", attempt + 1, bad_volume,
                     bad_mute)
            time.sleep(RESTORE_RETRY_SECONDS)
            self._apply_volume_mute(snap, bad_volume, bad_mute)

    # --- internals ------------------------------------------------------------------

    def _silence_alarm(self) -> None:
        """Forget the running alarm sound (loop, ramp, sfx timer) and stop an sfx still playing."""
        if self._sfx_used:
            self._kodi.stop_sfx()
        self._reset_alarm()

    def _other_media_playing(self) -> bool:
        """True when a player is active that is not the alarm's own sound. In the sfx stage the alarm plays through no
        player at all, so anything active is the user's, except a player still holding the alarm's own sound or its
        fallback (a stuck player left behind by the failed sound start): that one must not end the last-resort sfx. A
        failing read of the player list counts as no (the sfx is the last resort, keep it going); a player whose file
        cannot be read counts as other media."""
        try:
            players = self._active_players()
        except KodiRpcError as exc:
            log.warning("Player.GetActivePlayers failed: %s", exc)
            return False
        own = {os.path.normpath(p) for p in (self._sound_path, self._fallback_path) if isinstance(p, str) and p}
        for player in players:
            reply = self._try_rpc("Player.GetItem", {"playerid": player["playerid"], "properties": ["file"]})
            item = ((reply or {}).get("result") or {}).get("item") or {}
            playing = item.get("file")
            if not isinstance(playing, str) or os.path.normpath(playing) not in own:
                return True
        return False

    def _read_volume_mute(self) -> Optional[tuple]:
        reply = self._try_rpc("Application.GetProperties", {"properties": ["volume", "muted"]})
        app = (reply or {}).get("result") or {}
        if "volume" not in app or "muted" not in app:
            return None
        return int(app["volume"]), bool(app["muted"])

    def _revert_volume_mute(self, before: Optional[tuple], override_mute: bool,
                            set_volume: int) -> None:
        """The alarm never started: put back the volume and mute that take_over changed."""
        if before is None:
            return
        volume, muted = before
        if volume != set_volume:
            self._try_rpc("Application.SetVolume", {"volume": volume})
        if override_mute and muted:
            self._try_rpc("Application.SetMute", {"mute": True})

    def _start_from(self, stage: str) -> bool:
        """Start the sound of `stage`, falling through to later stages while it fails."""
        if stage == STAGE_CUSTOM:
            if self._start_file(STAGE_CUSTOM, self._sound_path):
                return True
            log.warning("alarm sound %s failed to start, trying fallback", self._sound_path)
            stage = STAGE_DEFAULT
        if stage == STAGE_DEFAULT:
            if self._start_file(STAGE_DEFAULT, self._fallback_path):
                return True
            log.warning("fallback sound %s failed to start, trying sfx", self._fallback_path)
        self._stage = STAGE_SFX
        return self._start_sfx()

    def _start_file(self, stage: str, path: str) -> bool:
        if not self._kodi.play_file(path):
            # Kodi may still deliver an error event for this failed start; do not mistake
            # it for the next sound ending
            self._expected_stale += 1
            self._last_failed_play = self._clock()
            return False
        self._stage = stage
        self._last_start = self._clock()
        return True

    def _start_sfx(self) -> bool:
        self._sfx_used = True
        self._last_sfx = self._clock()  # also paces the retry after a failure
        try:
            self._kodi.play_sfx(self._fallback_path)
        except KodiRpcError as exc:
            log.warning("play_sfx failed: %s", exc)
            return False
        return True

    def _tick_ramp(self) -> None:
        ramp = self._ramp
        if ramp is None:
            return
        fraction = min(1.0, (self._clock() - self._ramp_started) / ramp.ramp_seconds)
        volume = int(round(ramp.start + (ramp.end - ramp.start) * fraction))
        if fraction >= 1.0:
            self._ramp = None
        if volume != self._last_volume:
            self._last_volume = volume
            self._try_rpc("Application.SetVolume", {"volume": volume})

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

    def _wait_for_player(self, media_type: Optional[str] = None) -> Optional[int]:
        """The id of the active player, waiting for one to appear; with several, the one of `media_type`."""
        polls = int(WAIT_MAX_SECONDS / WAIT_POLL_SECONDS)
        for i in range(polls):
            try:
                players = self._active_players()
            except KodiRpcError as exc:
                log.warning("Player.GetActivePlayers failed: %s", exc)
                return None
            if players:
                for player in players:
                    if media_type is not None and isinstance(player, dict) and player.get("type") == media_type:
                        return player["playerid"]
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
        playerid = self._wait_for_player(snap.media_type)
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

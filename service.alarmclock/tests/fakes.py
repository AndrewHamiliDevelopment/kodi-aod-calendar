"""In-memory stand-in for Kodi, implementing the KodiPort protocol with the real reply shapes."""
from __future__ import annotations

from typing import Callable, Dict, List, Optional, Set, Tuple

from resources.lib.playback import KodiRpcError

READ_ONLY = {"Player.GetActivePlayers", "Player.GetProperties", "Player.GetItem",
             "Playlist.GetItems", "Application.GetProperties", "info_label"}


def _time_dict(position_s: float) -> dict:
    total_ms = int(round(position_s * 1000))
    seconds, ms = divmod(total_ms, 1000)
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return {"hours": hours, "minutes": minutes, "seconds": seconds, "milliseconds": ms}


def _seconds(t: dict) -> float:
    return t["hours"] * 3600 + t["minutes"] * 60 + t["seconds"] + t["milliseconds"] / 1000.0


class FakeKodi:
    def __init__(self, now_playing: Optional[dict] = None, volume: int = 50, muted: bool = False,
                 playlist_survives_open: bool = True, fail_sfx: bool = False,
                 ignore_set_volume: int = 0):
        self.playlist_survives_open = playlist_survives_open
        self.fail_sfx = fail_sfx
        self.ignore_set_volume = ignore_set_volume  # first N SetVolume calls are recorded but ignored
        self.calls: List[Tuple] = []
        self.volume = volume
        self.muted = muted
        self.fail_play: Set[str] = set()
        self.fail_rpc: Set[str] = set()
        self.info: Dict[str, object] = {}  # info label -> value, e.g. {"MusicPlayer.Title": "Song"}
        self.fail_info = False
        self.players_override: Optional[list] = None  # a raw Player.GetActivePlayers answer (pictures, odd types)
        self.now_playing: Optional[dict] = None
        self._playlists: Dict[Tuple[int, int], Tuple[str, str]] = {}  # (id, pos) -> (type, file)
        self._ended_callback: Optional[Callable[[bool], None]] = None
        if now_playing is not None:
            self.start_playing(now_playing)

    @property
    def mutating_calls(self) -> List[Tuple]:
        return [c for c in self.calls if c[0] not in READ_ONLY]

    def start_playing(self, item: dict) -> None:
        self.now_playing = dict(item)
        pid, pos = item.get("playlist_id"), item.get("playlist_position")
        if pid is not None and pos is not None:
            self._playlists[(pid, pos)] = (item["type"], item["file"])

    def fire_ended(self, error: bool = False) -> None:
        """Kodi's onPlayBackEnded (error=False) or onPlayBackError (error=True)."""
        if self._ended_callback is not None:
            self._ended_callback(error)

    # --- KodiPort -------------------------------------------------------------------

    def set_ended_callback(self, callback: Callable[[bool], None]) -> None:
        self._ended_callback = callback

    def play_file(self, path: str) -> bool:
        self.calls.append(("play_file", path))
        if path in self.fail_play:
            return False
        if not self.playlist_survives_open:
            self._playlists.clear()
        self.now_playing = {"type": "audio", "file": path, "position_s": 0.0, "paused": False,
                            "playlist_id": None, "playlist_position": None}
        return True

    def info_label(self, label: str):
        """Like xbmc.getInfoLabel: the text of a label, "" when it is unknown."""
        self.calls.append(("info_label", label))
        if self.fail_info:
            raise KodiRpcError("info label %s failed" % label)
        return self.info.get(label, "")

    def play_sfx(self, path: str) -> None:
        self.calls.append(("play_sfx", path))
        if self.fail_sfx:
            raise KodiRpcError("play_sfx failed for %s" % path)

    def stop_sfx(self) -> None:
        self.calls.append(("stop_sfx",))

    def rpc(self, method: str, params: Optional[dict] = None) -> dict:
        params = params or {}
        self.calls.append((method, params))
        if method in self.fail_rpc:
            raise KodiRpcError("%s failed" % method)
        handler = getattr(self, "_rpc_" + method.replace(".", "_"), None)
        if handler is None:
            raise KodiRpcError("unknown method %s" % method)
        return {"jsonrpc": "2.0", "id": 1, "result": handler(params)}

    # --- RPC handlers ---------------------------------------------------------------

    def _rpc_Player_GetActivePlayers(self, params: dict) -> list:
        if self.players_override is not None:
            return list(self.players_override)
        if self.now_playing is None:
            return []
        audio = self.now_playing["type"] == "audio"
        return [{"playerid": 0 if audio else 1, "playertype": "internal",
                 "type": "audio" if audio else "video"}]

    def _rpc_Player_GetProperties(self, params: dict) -> dict:
        np = self.now_playing
        if np is None:
            raise KodiRpcError("no active player")
        pid, pos = np.get("playlist_id"), np.get("playlist_position")
        return {"time": _time_dict(np["position_s"]),
                "speed": 0 if np["paused"] else 1,
                "position": -1 if pos is None else pos,
                "playlistid": -1 if pid is None else pid}

    def _rpc_Player_GetItem(self, params: dict) -> dict:
        if self.now_playing is None:
            raise KodiRpcError("no active player")
        # like the real device: `file` is only present when it is requested
        item = {"label": self.now_playing["file"],
                "type": "song" if self.now_playing["type"] == "audio" else "movie"}
        if "file" in params.get("properties", []):
            item["file"] = self.now_playing["file"]
        return {"item": item}

    def _rpc_Playlist_GetItems(self, params: dict) -> dict:
        positions = [pos for (pid, pos) in self._playlists if pid == params["playlistid"]]
        if not positions:
            return {}
        items = []
        for pos in range(max(positions) + 1):
            entry = self._playlists.get((params["playlistid"], pos))
            items.append({"file": entry[1] if entry else "", "label": "", "type": "unknown"})
        return {"items": items}

    def _rpc_Player_Stop(self, params: dict) -> str:
        self.now_playing = None
        return "OK"

    def _rpc_Player_Open(self, params: dict) -> str:
        item = params["item"]
        if "file" in item:
            if not self.playlist_survives_open:
                self._playlists.clear()
            kind = "video" if item["file"].endswith((".mkv", ".mp4", ".avi")) else "audio"
            self.now_playing = {"type": kind, "file": item["file"], "position_s": 0.0,
                                "paused": False, "playlist_id": None, "playlist_position": None}
        else:
            key = (item["playlistid"], item["position"])
            if key not in self._playlists:
                raise KodiRpcError("unknown playlist item %r" % (key,))
            kind, path = self._playlists[key]
            self.now_playing = {"type": kind, "file": path, "position_s": 0.0, "paused": False,
                                "playlist_id": key[0], "playlist_position": key[1]}
        return "OK"

    def _rpc_Player_Seek(self, params: dict) -> dict:
        np = self.now_playing
        if np is None:
            raise KodiRpcError("no active player")
        stale = {"time": _time_dict(np["position_s"])}  # the real reply reports the old position
        np["position_s"] = _seconds(params["value"]["time"])
        return stale

    def _rpc_Player_PlayPause(self, params: dict) -> dict:
        np = self.now_playing
        if np is None:
            raise KodiRpcError("no active player")
        np["paused"] = not params.get("play", np["paused"])
        return {"speed": 0 if np["paused"] else 1}

    def _rpc_Player_GoTo(self, params: dict) -> str:
        if self.now_playing is not None:
            self.now_playing["playlist_position"] = params["to"]
        return "OK"

    def _rpc_Application_GetProperties(self, params: dict) -> dict:
        return {"volume": self.volume, "muted": self.muted}

    def _rpc_Application_SetVolume(self, params: dict) -> str:
        if self.ignore_set_volume > 0:
            self.ignore_set_volume -= 1
            return "OK"
        self.volume = params["volume"]
        return "OK"

    def _rpc_Application_SetMute(self, params: dict) -> str:
        self.muted = params["mute"]
        return "OK"


class MemorySettings:
    """In-memory SettingsPort (get/set of bool, int, str) for the tests and tools/dev_server.py."""

    def __init__(self, **values):
        self.values = dict(values)
        self.set_calls: List[Tuple] = []
        self.fail_set = False
        self.fail_get = False

    def get_bool(self, key: str, default: bool = False) -> bool:
        if self.fail_get:
            raise RuntimeError("settings are unreadable")
        value = self.values.get(key, default)
        return value if isinstance(value, bool) else default

    def get_int(self, key: str, default: int = 0) -> int:
        value = self.values.get(key, default)
        return value if isinstance(value, int) and not isinstance(value, bool) else default

    def get_str(self, key: str, default: str = "") -> str:
        value = self.values.get(key, default)
        return value if isinstance(value, str) and value != "" else default

    def set_str(self, key: str, value: str) -> None:
        self.set_calls.append((key, value))
        if self.fail_set:
            raise RuntimeError("settings are read-only")
        self.values[key] = value

    def set_bool(self, key: str, value: bool) -> None:
        self.set_calls.append((key, value))
        if self.fail_set:
            raise RuntimeError("settings are read-only")
        self.values[key] = value

"""Config load, validate, migrate and save (SPEC section 4).

Pure Python: no Kodi modules, so the service, the AOD script and the tests all share it. The service is
the only writer (ConfigStore, guarded by one lock); everybody else reads with read_config. A hand-edited
file that does not validate never takes the service down and is never overwritten silently.
"""
from __future__ import annotations

import copy
import json
import math
import os
import re
import shutil
import tempfile
import threading
import uuid
from datetime import date
from typing import Any, Callable, Dict, List, Optional, Tuple

from resources.lib import log

CURRENT_VERSION = 1
TEMPLATE_NAMES = ("clock", "clock_date", "image_clock", "ascii_clock", "split", "corner")
MAX_LAYERS = 20
SCREEN_W, SCREEN_H = 1920, 1080
# Upper bounds of the alarm and playback numbers: large enough for any real use, small enough that no datetime
# arithmetic (snooze, auto-stop, grace) can overflow and that a typo cannot silence every alarm.
MAX_SNOOZE_MINUTES = 180
MAX_SNOOZES = 20
MAX_AUTO_STOP_MINUTES = 720
MAX_RAMP_SECONDS = 3600
MAX_GRACE_MINUTES = 1440
MAX_PARAMS = 32            # keys in aod.custom.params
MAX_PARAM_TEXT = 200       # characters in a string value of aod.custom.params

DEFAULT_CONFIG: Dict[str, Any] = {
    "version": 1,
    "playback": {"resume_after_alarm": True, "restore_volume": True, "override_mute": True,
                 "yield_aod_to_playback": True, "grace_minutes": 5},
    "alarms": [],
    "aod": {
        "mode": "digital",
        "common": {"background": {"type": "solid", "value": "#000000"}, "dim_level": 0.6,
                   "burn_in_shift": True, "show_next_alarm": True},
        "digital": {"time_format": "24h", "show_seconds": True, "show_date": True,
                    "date_format": "dddd, d MMMM", "style": "thin", "size": "xl", "color": "#FFFFFF"},
        "analog": {"face": "classic", "show_seconds": True, "smooth_seconds": False,
                   "hand_color": "#FFFFFF", "show_date": True},
        "calendar": {"first_day": "mon", "week_numbers": False, "mark_alarm_days": True, "time_format": "24h"},
        "custom": {"template": "split", "params": {}, "layers": []},
    },
}


class ConfigError(ValueError):
    """Invalid config; the message starts with the dotted field path, e.g. 'alarms[0].time: ...'."""


# --- primitive validators: (value, path) -> normalized value ---------------------------

_COLOR_RE = re.compile(r"#[0-9A-Fa-f]{6}")
_TIME_RE = re.compile(r"[0-9]{2}:[0-9]{2}")
_DATE_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_UNSET = object()


def _is_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _join(path: str, key: str) -> str:
    return "%s.%s" % (path, key) if path else key


def _fail(path: str, msg: str) -> None:
    raise ConfigError("%s: %s" % (path, msg))


def _obj(v, path):
    if not isinstance(v, dict):
        _fail(path, "must be an object")
    return v


def _bool(v, path):
    if not isinstance(v, bool):
        _fail(path, "must be true or false")
    return v


def _str(v, path, nonempty=False, maxlen=None):
    if not isinstance(v, str):
        _fail(path, "must be a string")
    if nonempty and not v:
        _fail(path, "must not be empty")
    if maxlen is not None and len(v) > maxlen:
        _fail(path, "must be at most %d characters" % maxlen)
    return v


def _int(lo=None, hi=None):
    def check(v, path):
        if not _is_int(v):
            _fail(path, "must be an integer")
        if (lo is not None and v < lo) or (hi is not None and v > hi):
            _fail(path, "must be %s" % ("between %d and %d" % (lo, hi) if None not in (lo, hi) else ">= %d" % lo))
        return v
    return check


def _enum(*choices):
    def check(v, path):
        if not isinstance(v, str) or v not in choices:
            _fail(path, "must be one of %s" % ", ".join(choices))
        return v
    return check


def _unit(v, path):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 <= v <= 1:
        _fail(path, "must be a number between 0 and 1")
    return v


def _color(v, path):
    if not isinstance(v, str) or not _COLOR_RE.fullmatch(v):
        _fail(path, "must be a #RRGGBB color")
    return v.upper()


def _nonempty(v, path):
    return _str(v, path, nonempty=True)


def _section(src, path, defaults, fields):
    """Normalize the object `src` to exactly the keys in `fields`, filling gaps from `defaults`."""
    src = _obj(src, path)
    return {k: check(src[k] if k in src else copy.deepcopy(defaults[k]), _join(path, k))
            for k, check in fields.items()}


# --- alarms ----------------------------------------------------------------------------

_ALARM_DEFAULTS = {"label": "Alarm", "enabled": True, "one_shot_date": None, "sound": {"type": "default"},
                   "volume": {"start": 20, "end": 80, "ramp_seconds": 60}, "snooze_minutes": 9,
                   "max_snoozes": 3, "auto_stop_minutes": 30}


def _time(v, path):
    m = _TIME_RE.fullmatch(v) if isinstance(v, str) else None
    if not m or int(v[:2]) > 23 or int(v[3:]) > 59:
        _fail(path, "must be HH:MM (00:00-23:59)")
    return v


def _days(v, path):
    if not isinstance(v, list) or not all(_is_int(d) and 1 <= d <= 7 for d in v):
        _fail(path, "must be a list of weekday numbers 1-7")
    if len(set(v)) != len(v):
        _fail(path, "must not repeat a weekday")
    return sorted(v)


def _one_shot_date(v, path):
    if v is None:
        return None
    try:
        if not isinstance(v, str) or not _DATE_RE.fullmatch(v):
            raise ValueError(v)
        date.fromisoformat(v)
    except ValueError:
        _fail(path, "must be null or a valid YYYY-MM-DD date")
    return v


def _sound(v, path):
    v = _obj(v, path)
    if v.get("type") == "default":
        return {"type": "default"}
    if v.get("type") == "custom":
        return {"type": "custom", "id": _nonempty(v.get("id"), _join(path, "id"))}
    _fail(_join(path, "type"), "must be 'default' or 'custom'")


def _alarm(src, path):
    src = _obj(src, path)
    for key in ("id", "time"):
        if key not in src:
            _fail(_join(path, key), "is required")
    out = _section(src, path, {**_ALARM_DEFAULTS, "days": []}, {
        "id": _nonempty, "label": lambda v, p: _str(v, p, maxlen=100), "enabled": _bool, "time": _time,
        "days": _days, "one_shot_date": _one_shot_date, "sound": _sound,
        "volume": lambda v, p: _section(v, p, _ALARM_DEFAULTS["volume"], {
            "start": _int(0, 100), "end": _int(0, 100), "ramp_seconds": _int(0, MAX_RAMP_SECONDS)}),
        "snooze_minutes": _int(1, MAX_SNOOZE_MINUTES), "max_snoozes": _int(0, MAX_SNOOZES),
        "auto_stop_minutes": _int(1, MAX_AUTO_STOP_MINUTES),
    })
    if not out["days"] and out["one_shot_date"] is None:
        _fail(path, "needs at least one weekday in 'days' or a 'one_shot_date'")
    return out


def _alarms(v, path):
    if not isinstance(v, list):
        _fail(path, "must be a list")
    out = [_alarm(a, "%s[%d]" % (path, i)) for i, a in enumerate(v)]
    seen = set()
    for i, a in enumerate(out):
        if a["id"] in seen:
            _fail("%s[%d].id" % (path, i), "duplicate alarm id %r" % a["id"])
        seen.add(a["id"])
    return out


# --- AOD layers ------------------------------------------------------------------------

_ALIGN = _enum("left", "center", "right")
_SIZE_PX = _int(1, SCREEN_H)
_STYLE = _enum("thin", "regular", "bold")
_FORMAT_24_12 = _enum("24h", "12h")
# per layer type: field -> (validator, default); a default of _UNSET means the field is required
_LAYER_FIELDS = {
    "image": {"src": (_nonempty, _UNSET), "fit": (_enum("fit", "fill"), "fit")},
    "ascii": {"src": (_nonempty, _UNSET), "text": (_str, "")},
    "time": {"format": (_FORMAT_24_12, "24h"), "show_seconds": (_bool, False), "size": (_SIZE_PX, 200),
             "color": (_color, "#FFFFFF"), "align": (_ALIGN, "left"), "style": (_STYLE, "regular")},
    "date": {"format": (_nonempty, "dddd, d MMMM"), "size": (_SIZE_PX, 45), "color": (_color, "#FFFFFF"),
             "align": (_ALIGN, "left")},
    "text": {"text": (_str, ""), "size": (_SIZE_PX, 45), "color": (_color, "#FFFFFF"), "align": (_ALIGN, "left")},
    "next_alarm": {"size": (_SIZE_PX, 37), "color": (_color, "#FFFFFF"), "align": (_ALIGN, "left")},
}


def _layer(src, path):
    src = _obj(src, path)
    ltype = _enum(*_LAYER_FIELDS)(src.get("type"), _join(path, "type"))
    out = {"id": _nonempty(src.get("id"), _join(path, "id")), "type": ltype}
    for key in ("x", "y", "w", "h"):
        out[key] = _int(1 if key in ("w", "h") else 0)(src.get(key), _join(path, key))
    if out["x"] + out["w"] > SCREEN_W:
        _fail(_join(path, "w"), "x + w must be at most %d" % SCREEN_W)
    if out["y"] + out["h"] > SCREEN_H:
        _fail(_join(path, "h"), "y + h must be at most %d" % SCREEN_H)
    out["opacity"] = _unit(src.get("opacity", 1.0), _join(path, "opacity"))
    for key, (check, default) in _LAYER_FIELDS[ltype].items():
        if key in src:
            out[key] = check(src[key], _join(path, key))
        elif default is _UNSET:
            _fail(_join(path, key), "is required")
        else:
            out[key] = default
    return out


def _layers(v, path):
    if not isinstance(v, list):
        _fail(path, "must be a list")
    if len(v) > MAX_LAYERS:
        _fail(path, "at most %d layers are allowed" % MAX_LAYERS)
    out = [_layer(item, "%s[%d]" % (path, i)) for i, item in enumerate(v)]
    seen = set()
    for i, item in enumerate(out):
        if item["id"] in seen:
            _fail("%s[%d].id" % (path, i), "duplicate layer id %r" % item["id"])
        seen.add(item["id"])
    return out


def validate_layers(layers: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Normalize a layer list (a copy; the input is untouched). Errors are prefixed 'layers[...]'."""
    return _layers(layers, "layers")


# --- the whole config ------------------------------------------------------------------

def _background(v, path):
    v = _obj(v, path)
    btype = _enum("solid", "image")(v.get("type", "solid"), _join(path, "type"))
    vpath = _join(path, "value")
    if "value" in v:
        value = _color(v["value"], vpath) if btype == "solid" else _nonempty(v["value"], vpath)
    elif btype == "solid":
        value = "#000000"
    else:
        _fail(vpath, "is required for an image background")
    return {"type": btype, "value": value}


def _params(v, path):
    """`aod.custom.params`: a flat map of scalars (string, integer, number, true/false), at most MAX_PARAMS keys and
    MAX_PARAM_TEXT characters per string. Nothing nested: a deep value would recurse in every deep copy of the config."""
    v = _obj(v, path)
    if len(v) > MAX_PARAMS:
        _fail(path, "must have at most %d entries" % MAX_PARAMS)
    for key, value in v.items():
        where = _join(path, str(key)[:40])
        if isinstance(value, str):
            if len(value) > MAX_PARAM_TEXT:
                _fail(where, "must be at most %d characters" % MAX_PARAM_TEXT)
        elif isinstance(value, float):
            if not math.isfinite(value):
                _fail(where, "must be a finite number")
        elif not isinstance(value, (bool, int)):
            _fail(where, "must be a string, a number or true or false (nested values are not allowed)")
    return dict(v)


def _precheck_params(cfg: Any) -> None:
    """Run the params check before `migrate` deep-copies the whole config: a value nested hundreds of levels deep
    would make that copy hit the recursion limit."""
    try:
        params = cfg["aod"]["custom"]["params"]
    except (KeyError, TypeError):
        return
    if isinstance(params, dict):
        _params(params, "aod.custom.params")


def _aod(src, path):
    d = DEFAULT_CONFIG["aod"]
    src = _obj(src, path)
    out = {"mode": _enum("digital", "analog", "calendar", "custom")(
        src.get("mode", d["mode"]), _join(path, "mode"))}
    sections = {
        "common": {"background": _background, "dim_level": _unit, "burn_in_shift": _bool, "show_next_alarm": _bool},
        "digital": {"time_format": _FORMAT_24_12, "show_seconds": _bool, "show_date": _bool,
                    "date_format": _nonempty, "style": _STYLE, "size": _enum("s", "m", "l", "xl"), "color": _color},
        "analog": {"face": _enum("classic", "minimal", "bold"), "show_seconds": _bool, "smooth_seconds": _bool,
                   "hand_color": _color, "show_date": _bool},
        "calendar": {"first_day": _enum("mon", "sun", "sat"), "week_numbers": _bool, "mark_alarm_days": _bool,
                     "time_format": _FORMAT_24_12},
        "custom": {"template": _enum(*(TEMPLATE_NAMES + ("freeform",))), "params": _params, "layers": _layers},
    }
    for name, fields in sections.items():
        out[name] = _section(src.get(name, {}), _join(path, name), d[name], fields)
    return out


def validate(cfg: Dict[str, Any]) -> Dict[str, Any]:
    """Return a normalized deep copy of `cfg` (unknown keys dropped, gaps filled); the input is untouched."""
    _precheck_params(cfg)
    src = migrate(cfg)
    d = DEFAULT_CONFIG
    return {
        "version": CURRENT_VERSION,
        "playback": _section(src.get("playback", {}), "playback", d["playback"], {
            "resume_after_alarm": _bool, "restore_volume": _bool, "override_mute": _bool,
            "yield_aod_to_playback": _bool, "grace_minutes": _int(0, MAX_GRACE_MINUTES)}),
        "alarms": _alarms(src.get("alarms", []), "alarms"),
        "aod": _aod(src.get("aod", {}), "aod"),
    }


def new_alarm(**overrides: Any) -> Dict[str, Any]:
    """A fresh alarm dict with the SPEC defaults; overrides are applied as-is (not validated)."""
    alarm = {"id": str(uuid.uuid4()), "label": "Alarm", "enabled": True, "time": "07:00",
             "days": [1, 2, 3, 4, 5, 6, 7], "one_shot_date": None, "sound": {"type": "default"},
             "volume": {"start": 20, "end": 80, "ramp_seconds": 60}, "snooze_minutes": 9, "max_snoozes": 3,
             "auto_stop_minutes": 30}
    alarm.update(overrides)
    return copy.deepcopy(alarm)


# --- migration -------------------------------------------------------------------------

def _v0_to_v1(cfg: Dict[str, Any]) -> Dict[str, Any]:
    cfg["version"] = 1
    return cfg


MIGRATIONS: Dict[int, Callable[[Dict[str, Any]], Dict[str, Any]]] = {0: _v0_to_v1}


def migrate(cfg: Dict[str, Any]) -> Dict[str, Any]:
    """Upgrade `cfg` to CURRENT_VERSION (a new dict). A missing version means v0."""
    if not isinstance(cfg, dict):
        raise ConfigError("config: must be an object")
    out = copy.deepcopy(cfg)
    version = out.get("version", 0)
    if not _is_int(version) or version < 0:
        raise ConfigError("version: must be a non-negative integer")
    if version > CURRENT_VERSION:
        raise ConfigError("newer version %d (this add-on understands up to %d)" % (version, CURRENT_VERSION))
    while version < CURRENT_VERSION:
        out = MIGRATIONS[version](out)
        version = out["version"]
    return out


# --- file access -----------------------------------------------------------------------

def atomic_write_json(path: str, data: Any) -> None:
    """Write JSON to a temp file in the same directory, fsync it, then os.replace it over `path`."""
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=directory, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, ensure_ascii=False)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


_warned_params: set = set()   # (path, dropped keys) already reported: the window reads the file again and again


def _drop_bad_stored_params(raw: Any, path: str) -> None:
    """A stored config (hand-edited, or written by an older version) whose `aod.custom.params` holds a nested, oversized
    or non-finite value must not become wholly invalid: the alarms in it would stop ringing. Drop just the offending
    entries (or all of them when `params` is not an object) in place, with one WARNING per distinct problem. The API and
    `update` still reject such values with an error (they call `validate` directly)."""
    try:
        custom = raw["aod"]["custom"]
        params = custom["params"]
    except (KeyError, TypeError):
        return
    if isinstance(params, dict):
        kept, dropped = {}, []
        for key, value in params.items():
            try:
                if len(kept) >= MAX_PARAMS:
                    raise ConfigError("too many entries")
                _params({key: value}, "aod.custom.params")
            except ConfigError:
                dropped.append(str(key)[:40])
                continue
            kept[key] = value
        if not dropped:
            return
    else:
        kept, dropped = {}, ["(not an object)"]
    custom["params"] = kept
    marker = (path, tuple(dropped))
    if marker not in _warned_params and len(_warned_params) < 64:
        _warned_params.add(marker)
        log.warning("config %s: dropping %d invalid entr%s of aod.custom.params (%s); the rest of the config is used",
                    path, len(dropped), "y" if len(dropped) == 1 else "ies", ", ".join(dropped[:5]))


def _load_validated(path: str) -> Dict[str, Any]:
    with open(path, "r", encoding="utf-8") as fh:
        raw = json.load(fh)
    _drop_bad_stored_params(raw, path)
    return validate(raw)


def read_config(path: str) -> Dict[str, Any]:
    """Read-only load for other processes: the validated config, or a copy of the defaults on any problem."""
    try:
        return _load_validated(path)
    except Exception:  # missing, unreadable, invalid JSON or invalid values: never raise, never write
        return copy.deepcopy(DEFAULT_CONFIG)


class ConfigStore:
    """The service's single writer of config.json; every access is guarded by one RLock."""

    def __init__(self, path: str) -> None:
        self._path = path
        self._lock = threading.RLock()
        self._cfg = copy.deepcopy(DEFAULT_CONFIG)
        self._revision = 0
        self._last_error: Optional[str] = None
        self._sig: Optional[Tuple[int, int, int]] = None
        self._using_last_good = False
        self._last_good_path = path + ".last_good"
        self._last_good_saved: Optional[Dict[str, Any]] = None  # what <path>.last_good is known to hold

    @property
    def using_last_good(self) -> bool:
        """True while the in-memory config came from <path>.last_good because the main file is invalid."""
        return self._using_last_good

    @property
    def revision(self) -> int:
        return self._revision

    @property
    def last_error(self) -> Optional[str]:
        return self._last_error

    def _signature(self) -> Optional[Tuple[int, int, int]]:
        try:
            st = os.stat(self._path)
        except OSError:
            return None
        return (st.st_mtime_ns, st.st_size, st.st_ino)

    def _adopt(self, cfg: Dict[str, Any]) -> None:
        self._cfg = cfg
        self._revision += 1

    def _save_last_good(self, cfg: Dict[str, Any]) -> None:
        """Keep a copy of the config just adopted; skipped when it is already there. Never raises."""
        if self._last_good_saved == cfg:
            return
        try:
            with open(self._last_good_path, "r", encoding="utf-8") as fh:
                on_disk = json.load(fh)
        except Exception:
            on_disk = None
        if on_disk != cfg:
            try:
                atomic_write_json(self._last_good_path, cfg)
            except Exception as exc:
                log.warning("cannot save %s: %r", self._last_good_path, exc)
                return
        self._last_good_saved = copy.deepcopy(cfg)

    def load(self) -> Dict[str, Any]:
        """Initial load. A missing file gets the defaults written; an invalid one is left untouched.

        An invalid main file falls back to <path>.last_good when that is usable, else to the defaults.
        """
        with self._lock:
            self._sig = self._signature()
            self._using_last_good = False
            existed = True
            try:
                if self._sig is None and not os.path.lexists(self._path):
                    existed = False
                    cfg = copy.deepcopy(DEFAULT_CONFIG)
                    atomic_write_json(self._path, cfg)
                    self._sig = self._signature()
                else:
                    cfg = _load_validated(self._path)
                self._last_error = None
            except Exception as exc:
                self._last_error = str(exc)
                try:
                    cfg = _load_validated(self._last_good_path)
                    self._using_last_good = True
                    self._last_good_saved = copy.deepcopy(cfg)
                    log.error("config %s not usable, running on %s and leaving the file alone: %s",
                              self._path, self._last_good_path, exc)
                except Exception:
                    log.error("config %s not usable, running on defaults and leaving the file alone: %s",
                              self._path, exc)
                    cfg = copy.deepcopy(DEFAULT_CONFIG)
            self._adopt(cfg)
            if existed and self._last_error is None:
                self._save_last_good(cfg)
            return copy.deepcopy(cfg)

    def get(self) -> Dict[str, Any]:
        with self._lock:
            return copy.deepcopy(self._cfg)

    def update(self, mutator: Callable[[Dict[str, Any]], None]) -> Dict[str, Any]:
        """Mutate a copy, validate it, save it atomically, then adopt it. Any failure changes nothing."""
        with self._lock:
            work = copy.deepcopy(self._cfg)
            mutator(work)
            new = validate(work)
            if self._last_error is not None and os.path.exists(self._path):
                shutil.copyfile(self._path, self._path + ".corrupt")  # keep the user's text we are replacing
            atomic_write_json(self._path, new)
            self._sig = self._signature()
            self._last_error = None
            self._using_last_good = False
            self._adopt(new)
            self._save_last_good(new)
            return copy.deepcopy(new)

    def reload_if_changed(self) -> bool:
        """Poll the file; True only if a valid, different config was adopted. Bad files keep the last good."""
        with self._lock:
            sig = self._signature()
            if sig is None or sig == self._sig:
                return False
            self._sig = sig
            try:
                new = _load_validated(self._path)
            except Exception as exc:
                self._last_error = str(exc)
                log.warning("config %s changed but is invalid, keeping the last good config: %s", self._path, exc)
                return False
            self._last_error = None
            self._using_last_good = False
            if new == self._cfg:
                return False
            self._adopt(new)
            self._save_last_good(new)
            return True

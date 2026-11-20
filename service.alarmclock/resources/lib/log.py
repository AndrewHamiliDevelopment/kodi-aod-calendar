"""Logging helper: every line is prefixed so it can be grepped out of kodi.log.

`debug()` is gated by the add-on setting `debug_logging` (default off): nothing is emitted unless it is on. Kodi hides
LOGDEBUG unless Kodi's own debug logging is enabled, so when the setting is on the lines go out at LOGINFO with a
`DEBUG ` marker after the prefix. The setting is read from a FRESH `xbmcaddon.Addon()` (a long-lived Addon caches its
values) at most once per `DEBUG_CACHE_SECONDS`; with the setting off the common path is one clock read and a boolean
test. No lock is held (the web server and the service thread both log): a race can only make two threads read the
setting at once. Reading never raises; a failure keeps the last value (off at first).
"""
import time

import xbmc
import xbmcaddon

PREFIX = "[service.alarmclock] "
DEBUG_MARK = "DEBUG "
DEBUG_SETTING = "debug_logging"
DEBUG_CACHE_SECONDS = 5.0

_clock = time.monotonic          # test seam
_debug_on = False
_debug_checked_at = None         # clock value of the last read, None before the first
_debug_read_failed = False


def _read_debug_setting():
    """The raw setting value from a fresh Addon (test seam)."""
    return xbmcaddon.Addon().getSettingBool(DEBUG_SETTING)


def reset_debug_cache():
    """Forget the cached value so the next debug() reads the setting again."""
    global _debug_on, _debug_checked_at, _debug_read_failed
    _debug_on, _debug_checked_at, _debug_read_failed = False, None, False


def debug_enabled():
    """Whether debug lines are wanted right now (cached for DEBUG_CACHE_SECONDS); never raises."""
    global _debug_on, _debug_checked_at, _debug_read_failed
    try:
        now = _clock()
        checked = _debug_checked_at
        if checked is not None and 0 <= now - checked < DEBUG_CACHE_SECONDS:
            return _debug_on
        _debug_checked_at = now          # claimed first, so a failing read is also retried only after the interval
        try:
            raw = _read_debug_setting()
            _debug_on = raw is True
            _debug_read_failed = False
        except Exception:  # noqa: BLE001  (no Addon, unknown id, wrong type: keep the last value)
            if not _debug_read_failed:
                _debug_read_failed = True
                _emit(xbmc.LOGWARNING, "cannot read the %s setting, keeping debug logging as it was", (DEBUG_SETTING,))
        return _debug_on
    except Exception:  # noqa: BLE001
        return False


def _emit(level, msg, args):
    """Format and write one line. Never raises: not for a bad format string, not for text Kodi cannot take (a lone
    surrogate makes xbmc.log fail while encoding), not for a failing xbmc.log."""
    try:
        try:
            text = msg % args if args else str(msg)
        except Exception:  # noqa: BLE001  (a bad format string, or an argument whose __str__ fails)
            text = "%s %r" % (msg, args)  # a bad format string must never take the service down
        line = PREFIX + text
        try:
            xbmc.log(line, level)
        except Exception:  # noqa: BLE001
            try:
                xbmc.log(line.encode("utf-8", "replace").decode(), level)  # lone surrogates become "?"
            except Exception:  # noqa: BLE001
                pass
    except Exception:  # noqa: BLE001  (even the fallback formatting failed: drop the line)
        pass


def debug(msg, *args):
    try:
        if debug_enabled():
            _emit(xbmc.LOGINFO, DEBUG_MARK + str(msg), args)
    except Exception:  # noqa: BLE001  (logging must never take the service down)
        pass


def info(msg, *args):
    _emit(xbmc.LOGINFO, msg, args)


def warning(msg, *args):
    _emit(xbmc.LOGWARNING, msg, args)


def error(msg, *args):
    _emit(xbmc.LOGERROR, msg, args)

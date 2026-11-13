"""Logging helper: every line is prefixed so it can be grepped out of kodi.log."""
import xbmc

PREFIX = "[service.alarmclock] "


def _emit(level, msg, args):
    try:
        text = msg % args if args else str(msg)
    except (TypeError, ValueError):
        text = "%s %r" % (msg, args)  # a bad format string must never take the service down
    xbmc.log(PREFIX + text, level)


def debug(msg, *args):
    _emit(xbmc.LOGDEBUG, msg, args)


def info(msg, *args):
    _emit(xbmc.LOGINFO, msg, args)


def warning(msg, *args):
    _emit(xbmc.LOGWARNING, msg, args)


def error(msg, *args):
    _emit(xbmc.LOGERROR, msg, args)

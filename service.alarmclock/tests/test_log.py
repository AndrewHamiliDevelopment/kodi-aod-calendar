import xbmc

from resources.lib import log


def test_log_prefixes_formats_and_maps_levels(monkeypatch):
    seen = []
    monkeypatch.setattr(xbmc, "log", lambda msg, level=xbmc.LOGDEBUG: seen.append((msg, level)))
    monkeypatch.setattr(log, "_read_debug_setting", lambda: True)    # debug lines are gated (see test_hardening)
    log.reset_debug_cache()
    log.debug("d %s", 1)
    log.info("i %s %s", 2, "x")
    log.warning("w")
    log.error("e %d", 4)
    assert seen == [
        ("[service.alarmclock] DEBUG d 1", xbmc.LOGINFO),
        ("[service.alarmclock] i 2 x", xbmc.LOGINFO),
        ("[service.alarmclock] w", xbmc.LOGWARNING),
        ("[service.alarmclock] e 4", xbmc.LOGERROR),
    ]


def test_log_never_raises_on_bad_format_args(monkeypatch):
    monkeypatch.setattr(xbmc, "log", lambda msg, level=xbmc.LOGDEBUG: None)
    log.info("needs %s %s", "only one")  # logging must never take the service down

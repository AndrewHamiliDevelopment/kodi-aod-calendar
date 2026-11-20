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


def test_a_lone_surrogate_is_logged_with_a_replacement_instead_of_raising(monkeypatch):
    seen = []

    def strict_log(msg, level=xbmc.LOGDEBUG):
        msg.encode("utf-8")  # like Kodi's string conversion: a lone surrogate cannot be encoded
        seen.append((msg, level))

    monkeypatch.setattr(xbmc, "log", strict_log)
    log.info("name %s", "bad\ud800name")
    log.warning("raw \udc80 text")
    log.error("fine")
    assert seen == [("[service.alarmclock] name bad?name", xbmc.LOGINFO),
                    ("[service.alarmclock] raw ? text", xbmc.LOGWARNING),
                    ("[service.alarmclock] fine", xbmc.LOGERROR)]


def test_log_never_raises_when_xbmc_log_raises(monkeypatch):
    def broken(msg, level=xbmc.LOGDEBUG):
        raise RuntimeError("log is gone")

    monkeypatch.setattr(xbmc, "log", broken)
    monkeypatch.setattr(log, "_read_debug_setting", lambda: True)
    log.reset_debug_cache()
    log.debug("d")
    log.info("i")
    log.warning("w %s", "x")
    log.error("e")


def test_log_never_raises_when_the_arguments_cannot_be_formatted(monkeypatch):
    seen = []
    monkeypatch.setattr(xbmc, "log", lambda msg, level=xbmc.LOGDEBUG: seen.append(msg))

    class Hostile:
        def __str__(self):
            raise RuntimeError("no str")

        __repr__ = __str__

    log.info("value %s", Hostile())                   # neither %s nor %r works: the line is dropped, no raise
    log.info("%d", "not a number")                    # a bad format: the raw message and the arguments
    log.info(Hostile())                               # a message that cannot even be turned into text
    assert seen == ["[service.alarmclock] %d ('not a number',)"]

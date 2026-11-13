"""Throwaway spike for service.alarmclock (Task 2). Modes via argv[1]: rotate | fonts | coexist | locale."""
import sys
import threading
import time

import xbmc
import xbmcaddon
import xbmcgui

ADDON = xbmcaddon.Addon()


def log(msg, *args):
    xbmc.log("[spike] " + (msg % args if args else msg), xbmc.LOGINFO)


class SpikeWindow(xbmcgui.WindowXML):
    def __init__(self, *args, **kwargs):
        self.mode = kwargs.get("mode", "rotate")  # extra kwarg: the AOD window needs this pattern (Task 12)
        log("window __init__ mode=%s positional_args=%d", self.mode, len(args))

    def onInit(self):
        log("onInit mode=%s", self.mode)
        for cid in (200, 300, 301, 302):
            self.getControl(cid).setVisible(False)
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        try:
            getattr(self, "_mode_" + self.mode)()
        except Exception as exc:  # noqa: BLE001 - spike: report everything
            log("ERROR %r", exc)
        finally:
            self.close()

    def _mode_rotate(self):
        hand = self.getControl(200)
        hand.setVisible(True)
        for deg in (0, 90, 180, 270, 45):
            hand.setAnimations([("conditional", "effect=rotate start=%d end=%d center=auto time=0 condition=true" % (deg, deg))])
            log("ROT %d set", deg)
            time.sleep(3)
        log("ROT done")

    def _mode_fonts(self):
        for cid in (300, 301, 302):
            self.getControl(cid).setVisible(True)
        log("FONTS shown")
        time.sleep(8)

    def _mode_coexist(self):
        self.getControl(1).setVisible(False)  # transparent: playback stays visible underneath
        self.getControl(301).setVisible(True)
        log("COEXIST shown")
        time.sleep(15)


def dump_locale():
    groups = {"weekday_long": range(11, 18), "weekday_short": range(41, 48), "month_long": range(21, 33), "month_short": range(51, 63)}
    for name, ids in groups.items():
        log("LOCALE %s %s", name, [xbmc.getLocalizedString(n) for n in ids])


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "rotate"
    log("start argv=%s", sys.argv[1:])
    if mode == "locale":
        dump_locale()
    else:
        win = SpikeWindow("spike.xml", ADDON.getAddonInfo("path"), "Default", "1080i", mode=mode)
        win.doModal()
        del win
    log("end mode=%s", mode)

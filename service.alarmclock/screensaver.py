"""Screensaver entry (extension point xbmc.ui.screensaver): shows the AOD window as Kodi's screensaver.

Settings > Interface > Screensaver lists this add-on next to the idle auto-open (`auto_open_idle_minutes`). With the
add-on chosen as the screensaver the user can set the auto-open to 0. With both on, the first to trigger wins: the
window publishes `aod_open`, so the second one (AutoOpener, or this script) sees it and does nothing.
Kodi stops this script on any input; the window follows (see window.AodWindow, `screensaver` mode).
"""
from __future__ import annotations

import traceback

from resources.lib import ipc, log


def main() -> None:
    """Open the AOD window, blocking, unless it is already open. Never raises."""
    log.info("screensaver script started")
    try:
        if ipc.is_aod_open():
            log.info("screensaver: the AOD window is already open, nothing to do")
            return
        from resources.lib.aod import window  # lazy: importing this module stays cheap
        window.run_aod(auto_opened=True, screensaver=True)
        log.info("screensaver: the AOD window ended")
    except Exception:
        log.error("screensaver AOD window failed: %s", traceback.format_exc())


if __name__ == "__main__":
    main()

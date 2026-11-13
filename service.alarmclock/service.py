"""Background service entry point (stub; the real loop arrives in later tasks)."""
import xbmc

from resources.lib import log


def run():
    monitor = xbmc.Monitor()
    log.info("service started")
    while not monitor.waitForAbort(1):
        pass
    log.info("service stopped")


if __name__ == "__main__":
    run()

"""Script entry point: forwards ipc commands, otherwise opens the AOD window."""
from __future__ import annotations

import sys
import traceback

from resources.lib import ipc, log


def main(argv) -> None:
    args = list(argv[1:])
    if args and args[0] in ipc.COMMANDS:
        log.info("script sending command %s", args[0])
        ipc.send_command(args[0])
        return
    if not args or args[0] == "aod":
        auto = "auto" in args[1:]
        log.info("script opening the AOD window (auto=%s)", auto)
        try:
            from resources.lib.aod import window  # lazy: importing default stays cheap
            window.run_aod(auto_opened=auto)
        except Exception:
            log.error("AOD window failed: %s", traceback.format_exc())
        return
    log.info("script started argv=%s", args)


if __name__ == "__main__":
    main(sys.argv)

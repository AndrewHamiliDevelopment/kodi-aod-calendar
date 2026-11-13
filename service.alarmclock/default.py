"""Script entry point, launched by the user or the service (stub; the AOD window arrives in later tasks)."""
from __future__ import annotations

import sys

from resources.lib import ipc, log


def main(argv) -> None:
    args = list(argv[1:])
    if args and args[0] in ipc.COMMANDS:
        log.info("script sending command %s", args[0])
        ipc.send_command(args[0])
        return
    log.info("script started argv=%s", args)


if __name__ == "__main__":
    main(sys.argv)

"""Script entry point, launched by the user or the service (stub; the AOD window arrives in later tasks)."""
import sys

from resources.lib import log

if __name__ == "__main__":
    log.info("script started argv=%s", sys.argv[1:])

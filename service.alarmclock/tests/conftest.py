from __future__ import annotations

import os
import time

import pytest


@pytest.fixture
def us_eastern():
    """Run the test with the process time zone set to US Eastern (DST rules fixed by POSIX string)."""
    if not hasattr(time, "tzset"):
        pytest.skip("time.tzset is not available on this platform")
    old = os.environ.get("TZ")
    os.environ["TZ"] = "EST5EDT,M3.2.0,M11.1.0"
    time.tzset()
    try:
        yield
    finally:
        if old is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = old
        time.tzset()

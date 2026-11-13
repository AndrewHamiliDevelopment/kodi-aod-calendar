import os
import struct
import wave
from pathlib import Path

ADDON_ROOT = Path(__file__).resolve().parents[1]
WAV = str(ADDON_ROOT / "resources" / "sounds" / "default_alarm.wav")


def test_default_alarm_format():
    with wave.open(WAV) as w:
        assert (w.getnchannels(), w.getsampwidth(), w.getframerate()) == (1, 2, 22050)
        assert 10.0 <= w.getnframes() / 22050 <= 10.5
        frames = w.readframes(w.getnframes())
    assert 400_000 <= os.path.getsize(WAV) <= 500_000
    n = 22050 * 3 // 10
    tail = struct.unpack("<%dh" % n, frames[-n * 2:])
    assert all(s == 0 for s in tail)  # silent tail so loops restart cleanly

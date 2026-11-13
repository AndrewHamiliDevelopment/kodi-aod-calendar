#!/usr/bin/env python3
"""Generate the add-on's default alarm sound.

Original synthesis (no samples, no third-party audio), released CC0 / public domain.
Output: 22.05 kHz, 16-bit, mono WAV, about 10 seconds.

Pattern: a rising E-minor bell arpeggio (E5 G5 B5 E6), repeated 4 times,
with a short silent tail so a replay loop restarts cleanly.

Usage:
    python generate_default_alarm.py [output.wav]
"""
import math
import struct
import sys
import wave

SR = 22050                                  # sample rate (Hz)
NOTES = [659.25, 783.99, 987.77, 1318.51]   # E5 G5 B5 E6
# (amplitude, frequency ratio, decay time constant in seconds)
PARTIALS = [
    (1.00, 1.000, 0.90),
    (0.45, 2.005, 0.45),
    (0.22, 3.010, 0.28),
    (0.10, 4.120, 0.16),
]
NOTE_LEN = 1.4      # seconds each bell rings
STEP = 0.17         # seconds between notes of the arpeggio
GROUPS = 4          # how many times the arpeggio repeats
GROUP_LEN = 2.5     # seconds per repeat (arpeggio + ring + gap)
TAIL = 0.4          # silence at the end
PEAK = 0.80         # normalised peak (about -2 dBFS)


def bell(freq):
    n = int(SR * NOTE_LEN)
    out = [0.0] * n
    for amp, ratio, tau in PARTIALS:
        w = 2.0 * math.pi * freq * ratio / SR
        for i in range(n):
            t = i / SR
            attack = min(1.0, t / 0.004)
            out[i] += amp * attack * math.exp(-t / tau) * math.sin(w * i)
    return out


def main(path):
    bells = [bell(f) for f in NOTES]
    total = int(SR * (GROUPS * GROUP_LEN + TAIL))
    buf = [0.0] * total

    for g in range(GROUPS):
        for k, samples in enumerate(bells):
            start = int(SR * (g * GROUP_LEN + k * STEP))
            for i, s in enumerate(samples):
                if start + i < total:
                    buf[start + i] += s

    peak = max(abs(x) for x in buf) or 1.0
    scale = PEAK / peak

    fade_in = int(SR * 0.005)
    fade_out = int(SR * 0.05)
    frames = bytearray()
    for i, x in enumerate(buf):
        v = x * scale
        if i < fade_in:
            v *= i / fade_in
        if i >= total - fade_out:
            v *= (total - 1 - i) / fade_out
        frames += struct.pack("<h", int(max(-1.0, min(1.0, v)) * 32767))

    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(bytes(frames))
    print("wrote %s (%.1f s)" % (path, total / SR))


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "default_alarm.wav")

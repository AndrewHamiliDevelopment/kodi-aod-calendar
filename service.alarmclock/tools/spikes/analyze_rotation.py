"""Measure the angle (clockwise from 12 o'clock) of the red hand in spike screenshots."""
import math
import sys

from PIL import Image


def hand_angle(path):
    img = Image.open(path).convert("RGB")
    w, h = img.size
    px = img.load()
    pts = [(x, y) for y in range(h) for x in range(w) if px[x, y][0] > 200 and px[x, y][1] < 70 and px[x, y][2] < 70]
    if not pts:
        return (w, h), 0, None
    cx = sum(p[0] for p in pts) / len(pts) - w / 2
    cy = h / 2 - sum(p[1] for p in pts) / len(pts)      # up is positive
    return (w, h), len(pts), round(math.degrees(math.atan2(cx, cy)) % 360, 1)


for path in sys.argv[1:]:
    size, count, angle = hand_angle(path)
    print("%-24s size=%s red_px=%d measured_clockwise_deg=%s" % (path.split("/")[-1], size, count, angle))

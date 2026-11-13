"""Measure rendered text height (white pixels) in the three label bands of the font spike screenshot."""
import sys

from PIL import Image

BANDS = {"spike_xxl (480)": (40, 560), "spike_xl (200)": (600, 850), "unknown font": (880, 1040)}
img = Image.open(sys.argv[1]).convert("RGB")
px = img.load()
w, h = img.size
print("screenshot size", (w, h))
for name, (y0, y1) in BANDS.items():
    ys = [y for y in range(y0, min(y1, h)) for x in range(0, w, 2) if min(px[x, y]) > 200]
    xs = [x for x in range(0, w, 1) for y in range(y0, min(y1, h), 2) if min(px[x, y]) > 200]
    if ys:
        print("%-16s text height=%3d px  width=%4d px  (y %d-%d)" % (name, max(ys) - min(ys) + 1, max(xs) - min(xs) + 1, min(ys), max(ys)))
    else:
        print("%-16s no text found" % name)

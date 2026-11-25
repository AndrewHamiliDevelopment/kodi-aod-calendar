"""Fake Kodi controls and window for the calendar view tests: every call is recorded and the last state is kept."""
from __future__ import annotations

from resources.lib.aod import calendar_geometry as g


class FakeControl:
    """A control that records its calls. `fail` names the methods that raise (to test the failure handling)."""

    def __init__(self, fail=()):
        self.calls = []
        self.fail = set(fail)
        self.label = None
        self.font = None
        self.text_color = None
        self.visible = None
        self.position = None
        self.size = [None, None]
        self.image = None
        self.tint = None

    def _do(self, name, *args):
        if name in self.fail:
            raise RuntimeError("control failed: " + name)
        self.calls.append((name,) + args)

    def setLabel(self, label="", font=None, textColor=None, **kw):
        self._do("setLabel", label)
        self.label, self.font, self.text_color = label, font, textColor

    def setVisible(self, flag):
        self._do("setVisible", flag)
        self.visible = flag

    def setPosition(self, x, y):
        self._do("setPosition", x, y)
        self.position = (x, y)

    def setWidth(self, width):
        self._do("setWidth", width)
        self.size[0] = width

    def setHeight(self, height):
        self._do("setHeight", height)
        self.size[1] = height

    def setImage(self, path, *args):
        self._do("setImage", path)
        self.image = path

    def setColorDiffuse(self, color):
        self._do("setColorDiffuse", color)
        self.tint = color

    def named(self, name):
        return [c[1:] for c in self.calls if c[0] == name]


class FakeWindow:
    """getControl answers a FakeControl per id (created on first use); `fails` maps an id to the methods that raise."""

    def __init__(self, fails=None):
        self.fails = fails or {}
        self.controls = {}
        self.props = {}

    def getControl(self, cid):
        if cid not in self.controls:
            self.controls[cid] = FakeControl(self.fails.get(cid, ()))
        return self.controls[cid]

    def setProperty(self, key, value):
        self.props[key] = value

    def total_calls(self, ids):
        return sum(len(self.getControl(c).calls) for c in ids)

    # -- reading what was drawn -------------------------------------------------------------

    def pill(self, img, lbl):
        """(label, fill tint, text color, visible, (left, top, width, height)) of one pill; None until drawn."""
        i, label = self.getControl(img), self.getControl(lbl)
        rect = None if i.position is None else (i.position[0], i.position[1], i.size[0], i.size[1])
        return label.label, i.tint, label.text_color, i.visible and label.visible, rect


def month_pill(window, cell, slot):
    n = cell * g.MONTH_CAP + slot
    return window.pill(g.M_PILL_IMG_FIRST + n, g.M_PILL_LBL_FIRST + n)


def day_pill(window, i):
    return window.pill(g.D_PILL_IMG_FIRST + i, g.D_PILL_LBL_FIRST + i)


def event(title, start, end, color="#4FC3F7", all_day=False, feed="f1"):
    """A cache event dict (start and end as naive local ISO text)."""
    return {"feed_id": feed, "color": color, "title": title, "start": start, "end": end, "all_day": all_day}


def all_day_event(title, day, days=1, color="#4FC3F7", feed="f1"):
    from datetime import date, timedelta
    first = date.fromisoformat(day)
    return event(title, first.isoformat() + "T00:00:00", (first + timedelta(days=days)).isoformat() + "T00:00:00",
                 color, True, feed)


def cache_of(*events, feeds=()):
    return {"version": 1, "generated_at": None, "feeds": list(feeds), "events": list(events)}


def week_pill(window, day, slot):
    n = day * g.WEEK_DAY_POOL + slot
    return window.pill(g.W_PILL_IMG_FIRST + n, g.W_PILL_LBL_FIRST + n)

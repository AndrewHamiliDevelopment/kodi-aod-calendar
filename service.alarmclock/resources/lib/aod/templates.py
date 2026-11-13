"""Custom-mode templates: expand a template name + params into the layer list the AOD renders.

Pure logic (no xbmc). Every layer returned is fully populated, so `config.validate_layers(layers) == layers`.
Text layers (time, date, next_alarm) always stay inside the safe area; media layers may bleed to the edge.

Media params (`image`, `media`, `art`): an empty string means "no media chosen". The media layer, and the
dimming overlay that belongs to it, are then left out and the clock keeps its normal place.
"""
from __future__ import annotations

import copy
import math
import re
from typing import Any, Callable, Dict, List, Optional, Tuple

from resources.lib import config
from resources.lib.aod import digits

SIZE_PX = {"s": 120, "m": 200, "l": 320, "xl": 480}
DATE_PX = {"s": 30, "m": 45, "l": 64, "xl": 90}
SAFE_X, SAFE_Y = 96, 54
SCREEN_W, SCREEN_H = config.SCREEN_W, config.SCREEN_H
SAFE = (SAFE_X, SAFE_Y, SCREEN_W - 2 * SAFE_X, SCREEN_H - 2 * SAFE_Y)       # x, y, w, h

Rect = Tuple[int, int, int, int]
Layer = Dict[str, Any]

POSITIONS = ("tl", "tc", "tr", "ml", "mc", "mr", "bl", "bc", "br")
CORNERS = ("tl", "tr", "bl", "br")
_ALIGN_OF_COLUMN = {"l": "left", "c": "center", "r": "right"}

# Text lines (date, next alarm) are drawn in a font, so their width is an estimate: this many characters
# of this many em each. The font size shrinks (never the box) when the estimate exceeds the room.
LINE_CHARS, CHAR_EM, LINE_HEIGHT = 26, 0.6, 1.4
# 12-hour times are followed by AM/PM, drawn smaller than the digits: reserve a space and one digit width.
SUFFIX_RESERVE = " 8"
HALF_PAD = 48                  # gap between a split media half and the clock half
_COLOR_RE = re.compile(r"#[0-9A-Fa-f]{6}")


# --- small geometry helpers -------------------------------------------------------------

def _mk(layer_id: str, ltype: str, x: int, y: int, w: int, h: int, **fields: Any) -> Layer:
    layer = {"id": layer_id, "type": ltype, "x": int(x), "y": int(y), "w": int(w), "h": int(h), "opacity": 1.0}
    layer.update(fields)
    return layer


def _widest_time(fmt: str, seconds: bool) -> str:
    return ("88:88:88" if seconds else "88:88") + (SUFFIX_RESERVE if fmt == "12h" else "")


def _time_px(want: int, max_w: int, max_h: int, fmt: str, seconds: bool) -> int:
    """`want` clamped so the widest text for this format fits `max_w` and the row fits `max_h`."""
    return max(1, min(want, max_h, digits.fit_height(_widest_time(fmt, seconds), max_w)))


def _anchor(pos: str, region: Rect, w: int, h: int) -> Tuple[int, int, str]:
    """Place a w x h block at one of the 3x3 anchors of `region`: (x, y, text align for that column)."""
    rx, ry, rw, rh = region
    row, col = pos[0], pos[1]
    x = rx + {"l": 0, "c": (rw - w) // 2, "r": rw - w}[col]
    y = ry + {"t": 0, "m": (rh - h) // 2, "b": rh - h}[row]
    return x, y, _ALIGN_OF_COLUMN[col]


def _line(layer_id: str, ltype: str, px: int, max_w: int, **fields: Any) -> Layer:
    """A text line (date / next alarm) of font size <= px whose estimated width fits `max_w`."""
    px = max(1, min(px, int(max_w // (LINE_CHARS * CHAR_EM))))
    w = min(max_w, math.ceil(LINE_CHARS * CHAR_EM * px))
    return _mk(layer_id, ltype, 0, 0, w, round(px * LINE_HEIGHT), size=px, **fields)


def _time_layer(x: int, y: int, w: int, px: int, align: str, opts: Dict[str, Any]) -> Layer:
    return _mk("time", "time", x, y, w, px, format=opts["format"], show_seconds=opts["show_seconds"], size=px,
               color=opts["color"], align=align, style=opts["style"])


def _time_opts(style: str, color: str, fmt: str = "24h", seconds: bool = False) -> Dict[str, Any]:
    return {"style": style, "color": color, "format": fmt, "show_seconds": seconds}


def _stack(region: Rect, pos: str, want: int, lines: List[Layer], opts: Dict[str, Any]) -> List[Layer]:
    """The time with `lines` below it, as one block anchored at `pos` in `region`."""
    rx, ry, rw, rh = region
    gap = max(8, want // 10)
    px = _time_px(want, rw, rh - sum(l["h"] + gap for l in lines), opts["format"], opts["show_seconds"])
    time_w = digits.row_width(_widest_time(opts["format"], opts["show_seconds"]), px)
    block_w = max([time_w] + [l["w"] for l in lines])
    block_h = px + sum(gap + l["h"] for l in lines)
    x, y, align = _anchor(pos, region, block_w, block_h)
    out = [_time_layer(x, y, block_w, px, align, opts)]
    y += px
    for line in lines:
        y += gap
        line.update(x=x, y=y, w=block_w, align=align)
        out.append(line)
        y += line["h"]
    return out


def _inline(region: Rect, pos: str, want: int, line: Layer, opts: Dict[str, Any]) -> List[Layer]:
    """The time with `line` to its right, vertically centered on each other."""
    rx, ry, rw, rh = region
    gap = max(16, want // 6)
    px = _time_px(want, rw - gap - line["w"], rh, opts["format"], opts["show_seconds"])
    time_w = digits.row_width(_widest_time(opts["format"], opts["show_seconds"]), px)
    block_h = max(px, line["h"])
    x, y, align = _anchor(pos, region, time_w + gap + line["w"], block_h)
    line.update(x=x + time_w + gap, y=y + (block_h - line["h"]) // 2, align="left")
    return [_time_layer(x, y + (block_h - px) // 2, time_w, px, align, opts), line]


def _clock(region: Rect, pos: str, size: str, style: str, color: str) -> List[Layer]:
    return _stack(region, pos, SIZE_PX[size], [], _time_opts(style, color))


# --- params -----------------------------------------------------------------------------

def _select(key: str, label: str, options: Tuple[str, ...], default: str) -> Dict[str, Any]:
    return {"key": key, "type": "select", "label": label, "options": list(options), "default": default}


def _color(default: str = "#FFFFFF") -> Dict[str, Any]:
    return {"key": "color", "type": "color", "label": "Color", "default": default}


def _media(key: str, label: str) -> Dict[str, Any]:
    return {"key": key, "type": "media", "label": label, "default": ""}


def _style() -> Dict[str, Any]:
    return _select("style", "Digit style", digits.DIGIT_STYLES, "regular")


def _size(key: str, label: str, default: str) -> Dict[str, Any]:
    return _select(key, label, tuple(SIZE_PX), default)


def _check_param(spec: Dict[str, Any], value: Any, where: str) -> Any:
    kind = spec["type"]
    if kind == "select":
        if not isinstance(value, str) or value not in spec["options"]:
            raise ValueError("%s: must be one of %s" % (where, ", ".join(spec["options"])))
        return value
    if kind == "color":
        if not isinstance(value, str) or not _COLOR_RE.fullmatch(value):
            raise ValueError("%s: must be a #RRGGBB color" % where)
        return value.upper()
    if kind == "media":
        if not isinstance(value, str):
            raise ValueError("%s: must be a media id (empty for none)" % where)
        return value
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not spec["min"] <= value <= spec["max"]:
        raise ValueError("%s: must be a number between %s and %s" % (where, spec["min"], spec["max"]))
    return float(value)


# --- templates --------------------------------------------------------------------------

def _t_clock(p: Dict[str, Any]) -> List[Layer]:
    return _clock(SAFE, p["position"], p["size"], p["style"], p["color"])


def _t_clock_date(p: Dict[str, Any]) -> List[Layer]:
    opts = _time_opts(p["style"], p["color"])
    want = SIZE_PX[p["time_size"]]
    if p["layout"] == "inline":
        line = _line("date", "date", DATE_PX[p["date_size"]], SAFE[2] * 45 // 100, format="dddd, d MMMM",
                     color=p["color"], align="left")
        return _inline(SAFE, p["position"], want, line, opts)
    line = _line("date", "date", DATE_PX[p["date_size"]], SAFE[2], format="dddd, d MMMM", color=p["color"],
                 align="left")
    return _stack(SAFE, p["position"], want, [line], opts)


def _backdrop(src: str, fit: str) -> List[Layer]:
    return [_mk("image", "image", 0, 0, SCREEN_W, SCREEN_H, src=src, fit=fit)] if src else []


def _t_image_clock(p: Dict[str, Any]) -> List[Layer]:
    layers = _backdrop(p["image"], p["fit"])
    if layers and p["overlay"] > 0:
        layers.append(_mk("overlay", "image", 0, 0, SCREEN_W, SCREEN_H, src="builtin:black", fit="fill",
                          opacity=p["overlay"]))
    return layers + _clock(SAFE, p["clock_position"], "l", p["style"], "#FFFFFF")


def _t_corner(p: Dict[str, Any]) -> List[Layer]:
    return _backdrop(p["image"], "fill") + _clock(SAFE, p["clock_position"], p["clock_size"], p["style"],
                                                   "#FFFFFF")


def _halves(side: str) -> Tuple[Rect, Rect]:
    """(media half, text rect on the other half) for media on `side`; the text rect keeps a pad to the divider."""
    half = SCREEN_W // 2
    if side == "left":
        return (0, 0, half, SCREEN_H), (half + HALF_PAD, SAFE_Y, SCREEN_W - SAFE_X - half - HALF_PAD, SAFE[3])
    return (half, 0, half, SCREEN_H), (SAFE_X, SAFE_Y, half - HALF_PAD - SAFE_X, SAFE[3])


def _half_layout(media: str, kind: str, side: str, pos: str, style: str, with_date: bool) -> List[Layer]:
    media_rect, text_rect = _halves(side)
    layers: List[Layer] = []
    if media and kind == "image":
        layers.append(_mk("image", "image", *media_rect, src=media, fit="fill"))
    elif media:        # ascii art stays inside the safe area, on the media side
        mirror = _halves("right" if side == "left" else "left")[1]
        layers.append(_mk("ascii", "ascii", *mirror, src=media, text=""))
    lines = [_line("date", "date", DATE_PX["m"], text_rect[2], format="dddd, d MMMM", color="#FFFFFF",
                   align="left")] if with_date else []
    return layers + _stack(text_rect, pos, SIZE_PX["l"], lines, _time_opts(style, "#FFFFFF"))


def _t_split(p: Dict[str, Any]) -> List[Layer]:
    return _half_layout(p["media"], p["kind"], p["side"], "mc", p["style"], True)


def _t_ascii_clock(p: Dict[str, Any]) -> List[Layer]:
    return _half_layout(p["art"], "ascii", p["side"], p["clock_position"], p["style"], False)


_SIDE = ("left", "right")
_TEMPLATES: Dict[str, Tuple[str, List[Dict[str, Any]], Callable[[Dict[str, Any]], List[Layer]]]] = {
    "clock": ("Clock", [
        _select("position", "Position", POSITIONS, "mc"), _size("size", "Size", "xl"), _color(), _style(),
    ], _t_clock),
    "clock_date": ("Clock and date", [
        _select("position", "Position", POSITIONS, "mc"), _select("layout", "Layout", ("stacked", "inline"),
                                                                    "stacked"),
        _size("time_size", "Clock size", "l"), _size("date_size", "Date size", "m"), _color(), _style(),
    ], _t_clock_date),
    "image_clock": ("Image with clock", [
        _media("image", "Image"), _select("fit", "Fit", ("fit", "fill"), "fill"),
        {"key": "overlay", "type": "number", "label": "Darkening", "min": 0, "max": 1, "step": 0.1,
         "default": 0.4},
        _select("clock_position", "Clock position", POSITIONS, "mc"), _style(),
    ], _t_image_clock),
    "ascii_clock": ("ASCII art with clock", [
        _media("art", "ASCII art"), _select("side", "Art side", _SIDE, "left"),
        _select("clock_position", "Clock position", POSITIONS, "mc"), _style(),
    ], _t_ascii_clock),
    "split": ("Split screen", [
        _media("media", "Media"), _select("kind", "Media kind", ("image", "ascii"), "image"),
        _select("side", "Media side", _SIDE, "left"), _style(),
    ], _t_split),
    "corner": ("Corner clock", [
        _media("image", "Image"), _select("clock_position", "Corner", CORNERS, "br"),
        _size("clock_size", "Clock size", "m"), _style(),
    ], _t_corner),
}


def _resolve(template: str, params: Optional[Dict[str, Any]]) -> Tuple[Dict[str, Any], Callable]:
    if not isinstance(template, str) or template not in _TEMPLATES:
        raise ValueError("unknown template: %r" % (template,))
    if not isinstance(params, dict):
        raise ValueError("params must be an object")
    _, specs, build = _TEMPLATES[template]
    by_key = {s["key"]: s for s in specs}
    unknown = sorted(str(k) for k in params if k not in by_key)
    if unknown:
        raise ValueError("%s: unknown param %s" % (template, ", ".join(unknown)))
    merged = {k: _check_param(s, params[k] if k in params else s["default"], "%s.%s" % (template, k))
              for k, s in by_key.items()}
    return merged, build


def expand(template: str, params: Dict[str, Any]) -> List[Layer]:
    """Layers for `template`; `params` are merged over the template defaults. ValueError on anything unknown/bad."""
    merged, build = _resolve(template, params)
    return build(merged)


def describe() -> List[Dict[str, Any]]:
    """Template metadata for the editor, in `config.TEMPLATE_NAMES` order (a fresh copy on every call)."""
    return [{"name": name, "label": _TEMPLATES[name][0], "params": copy.deepcopy(_TEMPLATES[name][1])}
            for name in config.TEMPLATE_NAMES]


def effective_layers(custom_cfg: Dict[str, Any]) -> List[Layer]:
    """The layers to draw for `aod.custom`: the stored list for freeform, else the expanded template."""
    if custom_cfg["template"] == "freeform":
        return copy.deepcopy(custom_cfg["layers"])
    return expand(custom_cfg["template"], custom_cfg.get("params", {}))


def digital_layers(digital_cfg: Dict[str, Any], show_next_alarm: bool) -> List[Layer]:
    """Digital mode as layers: time, then date and next-alarm lines when enabled, centered in the safe area."""
    cfg = dict(config.DEFAULT_CONFIG["aod"]["digital"])
    cfg.update(digital_cfg)
    if cfg["size"] not in SIZE_PX:
        raise ValueError("digital.size: must be one of %s" % ", ".join(SIZE_PX))
    want = SIZE_PX[cfg["size"]]
    color = cfg["color"].upper()
    date_px = min(60, max(28, round(want / 10)))
    lines: List[Layer] = []
    if cfg["show_date"]:
        lines.append(_line("date", "date", date_px, SAFE[2], format=cfg["date_format"], color=color, align="center"))
    if show_next_alarm:
        lines.append(_line("next_alarm", "next_alarm", round(date_px * 0.8), SAFE[2], color=color, align="center"))
    opts = _time_opts(cfg["style"], color, cfg["time_format"], bool(cfg["show_seconds"]))
    return _stack(SAFE, "mc", want, lines, opts)

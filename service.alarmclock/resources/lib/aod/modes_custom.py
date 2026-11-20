"""AOD layer renderer (digital and custom modes): pure planning plus the thin class that drives Kodi controls.

A mode is a list of layers (see templates.py). `plan_controls` turns it into ControlSpecs (pure, no xbmc;
the remote server uses it too); `LayerRenderer` creates one Kodi control per spec with `addControl` and, on
every tick, replans and only touches what changed. xbmcgui is imported lazily inside `make_control`.

Conventions worth knowing:
* Opacity lives in the colour alpha (`#AARRGGBB` strings): `ControlImage.setColorDiffuse` and the label
  text colour both honour it, so no extra animation or control property is needed.
* For an `image` spec `align` carries the layer's fit ("fit" keeps the aspect ratio, "fill" covers the
  box); glyph sprites have `align=None` (stretched to their exact box). Labels use left/center/right.
* Controls made with `addControl` sit above every XML control, including the skin's dim overlay (9004):
  the renderer therefore draws its own dim overlay last (`set_dim`) and takes the burn-in shift itself
  (`set_offset`), because the XML group that carries the shift does not contain them.
* While an alarm rings the window suspends the renderer (`set_suspended`): its controls and dim overlay are
  removed, so the XML ringing group (which they would otherwise cover) is fully visible and undimmed.
"""
from __future__ import annotations

import copy
import math
import os
import threading
import traceback
from dataclasses import dataclass
from datetime import datetime
from typing import Callable, Dict, List, NamedTuple, Optional, Set, Tuple

from resources.lib import config, log
from resources.lib.aod import digits, formats, templates

MAX_CONTROLS = 400                  # a generous bound on the controls one tick may create
AMPM_EM = 0.25                      # AM/PM label size relative to the digit height
AMPM_GAP_EM = 0.08                  # gap between the last digit and the label, in digit heights
MIN_LABEL_PX, MAX_LABEL_PX = 37, 70  # the smallest and largest skin fonts
LABEL_WIDTH_EM = 1.6                # width of "AM"/"PM" in ems of the label font
LABEL_HEIGHT_EM = 1.4

DIM_OVERLAY = (-16, -16, 1952, 1112)  # the same oversize box as the skin's dim image (9004)
DIM_MEDIA = "builtin:black"

BUILTIN_PREFIX = "builtin:"
MAX_REPORTED_MISSING = 64           # distinct missing media ids remembered for the one-line-each warning
MEDIA_SUBDIR = ("resources", "media")

_ASPECT = {"fill": 1, "fit": 2}     # xbmcgui.ControlImage aspectRatio: 0 stretch, 1 scale up (cover), 2 scale down
_LABEL_ALIGN = {"left": 4, "center": 6, "right": 5}   # XBFONT_CENTER_Y combined with left / center_x / right


@dataclass(frozen=True)
class RenderContext:
    names: formats.Names
    next_alarm: Optional[Tuple[str, datetime]]
    snooze_until: Optional[datetime]


@dataclass(frozen=True)
class ControlSpec:
    kind: str                       # "image" or "label"
    x: int
    y: int
    w: int
    h: int
    texture: Optional[str]
    text: Optional[str]
    font: Optional[str]
    color: Optional[str]            # "#RRGGBB" tint / text colour; None means untinted (white)
    align: Optional[str]            # labels: left/center/right; images: "fit"/"fill" or None for glyphs
    opacity: float


class Plan(NamedTuple):
    specs: List[ControlSpec]
    truncated: bool                 # the control cap cut the last layers
    errors: List[Tuple[str, str]]   # (layer id, error) for layers that could not be planned


# --- media -----------------------------------------------------------------------------------

def resolve_builtin(addon_dir: str, media_id) -> Optional[str]:
    """`builtin:<name>` -> <addon>/resources/media/<name>.png; anything else (or an unsafe name) -> None."""
    if not isinstance(media_id, str) or not media_id.startswith(BUILTIN_PREFIX):
        return None                 # stored (uploaded) media ids resolve through `make_resolver(stored=...)`
    name = media_id[len(BUILTIN_PREFIX):]
    if not name or "\\" in name or "\x00" in name or ".." in name or ":" in name or "%" in name:
        return None
    parts = name.split("/")
    if any(part in ("", ".") for part in parts):
        return None                 # absolute paths ("/x"), empty segments and "./" are not media names
    base = os.path.join(addon_dir, *MEDIA_SUBDIR)
    return os.path.join(base, *parts) + ".png"


def make_resolver(addon_dir: str, check_exists: bool = False,
                  stored: Optional[Callable[[str], Optional[str]]] = None) -> Callable[[str], Optional[str]]:
    """A `resolve_media` for the renderer. Built-in ids map into the add-on; with `check_exists` a missing built-in
    file resolves to None (remembered). Any other id is an uploaded image: `stored` (e.g. `Media.path_for`) maps it to
    a file path or None. Those answers are NOT remembered, because the uploader is another process and an image can
    arrive after a first miss. Without `stored`, non-built-in ids resolve to None."""
    cache: Dict[str, Optional[str]] = {}
    missing: Set[str] = set()       # ids already reported as missing; cleared for an id once it resolves again

    def note(media_id, path: Optional[str]) -> Optional[str]:
        """One WARNING per missing id (the clock asks every second); the layer using it is simply not drawn."""
        key = repr(media_id)[:80]
        if path is not None:
            missing.discard(key)
        elif key not in missing and len(missing) < MAX_REPORTED_MISSING:
            missing.add(key)
            log.warning("media %s not found, the layers using it are not drawn", key)
        return path

    def resolve(media_id: str) -> Optional[str]:
        if isinstance(media_id, str) and not media_id.startswith(BUILTIN_PREFIX):
            if stored is None:
                return None
            try:
                path = stored(media_id)
            except Exception as exc:  # noqa: BLE001  (a broken media store must not break the clock)
                if "lookup" not in missing:       # once until a lookup works again, not once per tick
                    missing.add("lookup")
                    log.warning("stored media lookup failed: %r", exc)
                return None
            missing.discard("lookup")
            return note(media_id, path)
        if media_id in cache:
            return cache[media_id]
        path = resolve_builtin(addon_dir, media_id)
        if path is not None and check_exists and not os.path.isfile(path):
            path = None
        cache[media_id] = note(media_id, path)
        return path

    return resolve


# --- pure planning ----------------------------------------------------------------------------

def _argb(color: Optional[str], opacity: float) -> str:
    """The Kodi colour string: alpha from the opacity, RGB from "#RRGGBB" (white when untinted)."""
    rgb = (color or "#FFFFFF")[1:].upper()
    alpha = round(min(1.0, max(0.0, float(opacity))) * 255)
    return "%02X%s" % (alpha, rgb)


def _label_spec(layer: dict, text: str) -> ControlSpec:
    return ControlSpec("label", layer["x"], layer["y"], layer["w"], layer["h"], None, text,
                       formats.font_for_px(int(layer["size"])), layer["color"], layer["align"],
                       float(layer["opacity"]))


def _plan_time(layer: dict, resolve_media: Callable[[str], Optional[str]], now: datetime) -> List[ControlSpec]:
    text, suffix = formats.format_time(now, layer["format"], bool(layer["show_seconds"]))
    size, x, y, w, h = int(layer["size"]), layer["x"], layer["y"], layer["w"], layer["h"]
    align, opacity, color = layer["align"], float(layer["opacity"]), layer["color"]
    label_px = max(1, round(size * AMPM_EM))
    font_px = min(MAX_LABEL_PX, max(MIN_LABEL_PX, label_px))
    label_w = min(w, math.ceil(font_px * LABEL_WIDTH_EM))
    label_h = min(h, math.ceil(font_px * LABEL_HEIGHT_EM))
    gap = round(size * AMPM_GAP_EM)
    box_w = w
    if suffix and align == "right":
        box_w = max(0, w - gap - label_w)           # keep room for the label to the right of the digits
    glyphs = digits.plan_digit_row(text, size, layer["style"], align, box_w)
    top = y + max(0, (h - size) // 2)
    specs: List[ControlSpec] = []
    for glyph in glyphs:
        texture = resolve_media(glyph.texture)
        if texture is not None:
            specs.append(ControlSpec("image", x + glyph.x, top + glyph.y, glyph.w, glyph.h, texture, None, None,
                                     color, None, opacity))
    if suffix:
        end = x + glyphs[-1].x + glyphs[-1].w if glyphs else x
        label_x = max(x, min(end + gap, x + w - label_w))      # right after the digits, never outside the box
        specs.append(ControlSpec("label", label_x, max(y, top + size - label_h), label_w, label_h, None, suffix,
                                 formats.font_for_px(label_px), color, "left", opacity))
    return specs


def _plan_layer(layer: dict, resolve_media: Callable[[str], Optional[str]], now: datetime,
                ctx: RenderContext) -> List[ControlSpec]:
    ltype = layer["type"]
    if ltype == "time":
        return _plan_time(layer, resolve_media, now)
    if ltype == "date":
        return [_label_spec(layer, formats.format_date(now.date(), layer["format"], ctx.names))]
    if ltype == "text":
        return [_label_spec(layer, layer["text"])]
    if ltype == "next_alarm":
        text = (formats.format_snooze(ctx.snooze_until) if ctx.snooze_until is not None
                else formats.format_next_alarm(ctx.next_alarm, ctx.names))
        return [_label_spec(layer, text)]
    if ltype in ("image", "ascii"):
        texture = resolve_media(layer["src"])
        if texture is None:
            return []
        fit = layer.get("fit", "fit") if ltype == "image" else "fit"
        return [ControlSpec("image", layer["x"], layer["y"], layer["w"], layer["h"], texture, None, None, None, fit,
                            float(layer["opacity"]))]
    raise ValueError("unknown layer type: %r" % (ltype,))


def _plan(layers: List[dict], resolve_media: Callable[[str], Optional[str]], now: datetime, ctx: RenderContext,
          max_controls: int) -> Plan:
    specs: List[ControlSpec] = []
    errors: List[Tuple[str, str]] = []
    truncated = False
    for layer in layers:
        try:
            planned = _plan_layer(layer, resolve_media, now, ctx)
        except Exception as exc:                    # one broken layer must not blank the others
            errors.append((str(layer.get("id") if isinstance(layer, dict) else layer), "%s: %s"
                           % (type(exc).__name__, exc)))
            continue
        if len(specs) + len(planned) > max_controls:
            truncated = True
            break
        specs.extend(planned)
    return Plan(specs, truncated, errors)


def plan_controls(layers: List[dict], resolve_media: Callable[[str], Optional[str]], now: datetime,
                  ctx: RenderContext) -> List[ControlSpec]:
    """The controls that draw `layers` now, in layer order; unresolvable media and unplannable layers are dropped."""
    return _plan(layers, resolve_media, now, ctx, MAX_CONTROLS).specs


def select_layers(mode: str, digital_cfg: dict, custom_cfg: dict,
                  show_next_alarm: bool) -> Tuple[List[dict], Optional[str]]:
    """The layers to draw for a mode, and an error text when it had to fall back (never a blank screen).

    Custom: the stored freeform layers or the expanded template; if that raises (a stale param left over from a
    template switch, say) the digital layout is used, and if that raises too the default digital layout.
    """
    error: Optional[str] = None
    if mode == "custom":
        try:
            return templates.effective_layers(custom_cfg), None
        except Exception as exc:
            error = "custom layout unusable (%s: %s); using the digital layout" % (type(exc).__name__, exc)
    try:
        return templates.digital_layers(digital_cfg, show_next_alarm), error
    except Exception as exc:
        error = "%s; digital layout unusable (%s: %s); using the default" % (error or "digital mode",
                                                                              type(exc).__name__, exc)
    return templates.digital_layers(config.DEFAULT_CONFIG["aod"]["digital"], show_next_alarm), error


# --- Kodi ---------------------------------------------------------------------------------------

def make_control(spec: ControlSpec, dx: int, dy: int):
    """The Kodi control for a spec, positioned with the burn-in shift (xbmcgui is imported here, lazily)."""
    import xbmcgui
    argb = _argb(spec.color, spec.opacity)
    if spec.kind == "image":
        return xbmcgui.ControlImage(spec.x + dx, spec.y + dy, spec.w, spec.h, spec.texture or "",
                                    aspectRatio=_ASPECT.get(spec.align or "", 0), colorDiffuse=argb)
    return xbmcgui.ControlLabel(spec.x + dx, spec.y + dy, spec.w, spec.h, formats.neutralise_label(spec.text or ""),
                                font=spec.font,
                                textColor=argb, alignment=_LABEL_ALIGN.get(spec.align or "left", 4))


def _structure(spec: ControlSpec) -> tuple:
    return (spec.kind, spec.x, spec.y, spec.w, spec.h, spec.font, spec.align)


class _Live:
    """One created control and what has actually been applied to it (a failed call is retried next tick)."""
    __slots__ = ("spec", "control", "texture", "tint", "label", "offset")

    def __init__(self, spec: ControlSpec, control, offset: Tuple[int, int]):
        self.spec = spec            # what the last plan wants
        self.control = control      # None when Kodi refused to create it
        self.texture = spec.texture                           # applied state, per field
        self.tint = (spec.color, spec.opacity)
        self.label = (spec.text, spec.color, spec.opacity)
        self.offset = offset


_INDEXED_KEYS = ("create ", "move ", "image ", "tint ", "label ", "remove ")   # keyed by control index


class LayerRenderer:
    """Draws a layer list with dynamically added Kodi controls; all calls are serialised by one lock.

    clear() kills the instance: afterwards every method does nothing (the window makes a fresh renderer),
    which also closes the race with a tick thread that still holds a reference.
    """

    def __init__(self, window, resolve_media: Callable[[str], Optional[str]],
                 control_factory: Optional[Callable[[ControlSpec, int, int], object]] = None,
                 max_controls: int = MAX_CONTROLS):
        self._window = window
        self._resolve = resolve_media
        self._factory = control_factory
        self._max = max_controls
        self._lock = threading.RLock()
        self._dead = False
        self._layers: List[dict] = []
        self._dim = 0.0
        self._suspended = False
        self._offset: Tuple[int, int] = (0, 0)
        self._live: List[_Live] = []
        self._key: Optional[list] = None
        self._failing: Set[str] = set()

    @property
    def specs(self) -> List[ControlSpec]:
        with self._lock:
            return [item.spec for item in self._live]

    # -- failure handling --------------------------------------------------------------------

    def _guard(self, key: str, fn: Callable[[], object]) -> bool:
        """Run fn; on failure log once per key until it succeeds again."""
        try:
            fn()
        except Exception:
            if key not in self._failing:
                self._failing.add(key)
                log.error("layer renderer %s failed: %s", key, traceback.format_exc())
            return False
        self._failing.discard(key)
        return True

    def _note(self, key: str, message: str) -> None:
        if key not in self._failing:
            self._failing.add(key)
            log.error("layer renderer: %s", message)

    # -- public ---------------------------------------------------------------------------------

    def apply(self, layers: List[dict]) -> None:
        """Use these layers from the next tick on (the controls are only rebuilt when the structure changes)."""
        with self._lock:
            if not self._dead:
                self._layers = copy.deepcopy(list(layers or []))

    def set_dim(self, level: float) -> None:
        """Darken everything the renderer draws with a black overlay of this opacity (0 = none)."""
        with self._lock:
            if not self._dead:
                self._dim = min(1.0, max(0.0, float(level)))

    def set_suspended(self, suspended: bool) -> None:
        """While suspended nothing is drawn: every control (content and dim overlay) is removed at once and
        ticks do nothing, so the window can show something above the layers (the ringing UI). Resuming
        redraws everything on the next tick."""
        with self._lock:
            if self._dead or self._suspended == bool(suspended):
                return
            self._suspended = bool(suspended)
            if self._suspended:
                self._remove_all()

    def set_offset(self, dx: int, dy: int) -> None:
        """Burn-in shift: move every control the renderer created (they sit outside the XML group)."""
        with self._lock:
            if self._dead:
                return
            self._offset = (dx, dy)
            self._sync_positions()

    def clear(self) -> None:
        """Remove every control and kill the renderer: later calls do nothing."""
        with self._lock:
            self._dead = True
            self._remove_all()
            self._layers = []
            self._dim = 0.0

    def tick(self, now: datetime, ctx: RenderContext) -> None:
        with self._lock:
            if self._dead or self._suspended:
                return
            specs = self._plan(now, ctx)
            key = [_structure(spec) for spec in specs]
            if key != self._key or len(self._live) != len(specs):
                self._rebuild(specs, key)
            else:
                self._update(specs)
                self._sync_positions()

    # -- internals ------------------------------------------------------------------------------

    def _plan(self, now: datetime, ctx: RenderContext) -> List[ControlSpec]:
        reserve = 1 if self._dim > 0 else 0
        plan = _plan(self._layers, self._resolve, now, ctx, max(0, self._max - reserve))
        seen = set()
        for layer_id, message in plan.errors:
            seen.add("layer " + layer_id)
            self._note("layer " + layer_id, "layer %s skipped: %s" % (layer_id, message))
        self._failing.difference_update({k for k in self._failing if k.startswith("layer ")} - seen)
        if plan.truncated:
            self._note("limit", "more than %d controls, the last layers are not drawn (limit)" % self._max)
        else:
            self._failing.discard("limit")
        specs = list(plan.specs)
        if self._dim > 0 and specs:                 # the overlay only darkens layer controls that exist
            texture = self._resolve(DIM_MEDIA)
            if texture is not None:
                x, y, w, h = DIM_OVERLAY
                specs.append(ControlSpec("image", x, y, w, h, texture, None, None, "#000000", "fill", self._dim))
        return specs

    def _make(self, spec: ControlSpec):
        factory = self._factory or make_control
        return factory(spec, self._offset[0], self._offset[1])

    def _remove_all(self) -> None:
        for index, item in enumerate(self._live):
            if item.control is not None:
                self._guard("remove %d" % index, lambda c=item.control: self._window.removeControl(c))
        self._live = []
        self._key = None

    def _forget_indexed_failures(self) -> None:
        """Index-keyed log keys mean nothing once the control list changed: a later failure must be logged."""
        self._failing.difference_update({k for k in self._failing if k.startswith(_INDEXED_KEYS)})

    def _rebuild(self, specs: List[ControlSpec], key: list) -> None:
        self._remove_all()
        self._forget_indexed_failures()
        live: List[_Live] = []
        for index, spec in enumerate(specs):
            made: List[object] = []

            def create(spec=spec, made=made):
                control = self._make(spec)
                self._window.addControl(control)
                made.append(control)

            self._guard("create %d" % index, create)
            live.append(_Live(spec, made[0] if made else None, self._offset))
        self._live = live
        self._key = key

    def _sync_positions(self) -> None:
        """Move controls whose last successful position is not the wanted one (failures retry next time)."""
        dx, dy = self._offset
        for index, item in enumerate(self._live):
            if item.control is None or item.offset == (dx, dy):
                continue
            spec = item.spec

            def move(c=item.control, s=spec):
                c.setPosition(s.x + dx, s.y + dy)

            if self._guard("move %d" % index, move):
                item.offset = (dx, dy)

    def _update(self, specs: List[ControlSpec]) -> None:
        for index, (item, spec) in enumerate(zip(self._live, specs)):
            item.spec = spec
            control = item.control
            if control is None:
                continue
            if spec.kind == "image":
                if spec.texture != item.texture:
                    if self._guard("image %d" % index, lambda c=control, s=spec: c.setImage(s.texture)):
                        item.texture = spec.texture
                if (spec.color, spec.opacity) != item.tint:
                    if self._guard("tint %d" % index,
                                   lambda c=control, s=spec: c.setColorDiffuse(_argb(s.color, s.opacity))):
                        item.tint = (spec.color, spec.opacity)
            elif (spec.text, spec.color, spec.opacity) != item.label:
                if self._guard("label %d" % index, lambda c=control, s=spec: c.setLabel(
                        formats.neutralise_label(s.text or ""), font=s.font, textColor=_argb(s.color, s.opacity))):
                    item.label = (spec.text, spec.color, spec.opacity)

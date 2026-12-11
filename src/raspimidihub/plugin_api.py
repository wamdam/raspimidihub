"""Plugin API for RaspiMIDIHub virtual instruments.

Plugin authors import from this module to create plugins. Each plugin is a
Python class that inherits from PluginBase and declares params, callbacks,
and I/O metadata. The framework handles threading, ALSA ports, UI rendering,
clock distribution, and persistence.

Example::

    from raspimidihub.plugin_api import (
        PluginBase, Group, Radio, Wheel, Button, Fader,
    )

    class MyPlugin(PluginBase):
        NAME = "My Plugin"
        DESCRIPTION = "Does something cool"
        AUTHOR = "You"
        VERSION = "1.0"

        params = [
            Group("Controls", [
                Wheel("speed", "Speed", min=1, max=10, default=5),
                Button("active", "Active", default=True, color="green"),
            ]),
        ]

        def on_note_on(self, channel, note, velocity):
            self.send_note_on(channel, note, velocity)
"""

from dataclasses import dataclass, field
from typing import Any

# ---------------------------------------------------------------------------
# Parameter types — declare UI controls, framework renders them
# ---------------------------------------------------------------------------

@dataclass
class Param:
    """Base for all param types."""
    name: str
    label: str
    visible_when: tuple | None = field(default=None, kw_only=True)  # (param_name, value_or_list)
    # Grid-column footprint in the param-row. Default 1u; set to 2/3/4
    # for wider controls (e.g. a fat horizontal fader spanning the row).
    span: int = field(default=1, kw_only=True)
    # If True, this param is shown only in the device-config panel
    # (Routing tab) and hidden on play surfaces (Controller fullscreen
    # page). Used for instance-level meta config like background colour.
    config_only: bool = field(default=False, kw_only=True)
    # Inverse of `config_only` — if True, this param renders only on
    # the /play surface (where displayCtx.playOnly is set) and is
    # hidden from the device-detail config panel. Used for performance
    # controls that would duplicate / crowd the same params already
    # visible in fullscreen.
    play_only: bool = field(default=False, kw_only=True)
    # Fine-resolution param (FSD-08): values are floats with `decimals`
    # places instead of integers. Bound MIDI 2.0 controllers drive the
    # param at their full resolution; MIDI 1.0 controllers and the UI
    # wheel still work, just coarser. Only meaningful on ranged types
    # (Wheel / Knob / Fader).
    fine: bool = field(default=False, kw_only=True)
    decimals: int = field(default=2, kw_only=True)

    def to_dict(self) -> dict:
        d = {"type": self.__class__.__name__.lower(), "name": self.name, "label": self.label}
        if self.visible_when:
            d["visible_when"] = {"param": self.visible_when[0], "value": self.visible_when[1]}
        if self.span and self.span > 1:
            d["span"] = self.span
        if self.config_only:
            d["config_only"] = True
        if self.play_only:
            d["play_only"] = True
        if self.fine:
            d["fine"] = True
            d["decimals"] = self.decimals
        return d


@dataclass
class Wheel(Param):
    """Scrollable drum wheel with momentum, tick sound, and boundary thud."""
    min: int = 0
    max: int = 127
    default: int = 0
    display_factor: float = 0  # if >0, display value*factor (e.g. 0.1 for Hz tenths)
    unit: str = ""  # suffix shown after value (e.g. "Hz", "%")
    labels: list[str] = field(default_factory=list)  # if set, show labels[value-min] instead of number
    mini: bool = False  # half-height variant for dense edit panels
    wide: bool = False  # wider face (120 px vs 80 px) for long label strings
    # Plugin-author default for the user-bindable MIDI CC popup. Seeds
    # the instance cc_map with {ch: None, cc: default_cc} on creation;
    # the user can override (or clear) via long-press on the control.
    # None = no default binding; the param is still bindable manually.
    default_cc: int | None = field(default=None, kw_only=True)

    def to_dict(self) -> dict:
        d = super().to_dict()
        d.update({"min": self.min, "max": self.max, "default": self.default})
        if self.labels:
            d["labels"] = self.labels
        if self.display_factor:
            d["display_factor"] = self.display_factor
        if self.unit:
            d["unit"] = self.unit
        if self.mini:
            d["mini"] = True
        if self.wide:
            d["wide"] = True
        if self.default_cc is not None:
            d["default_cc"] = self.default_cc
        return d


@dataclass
class Knob(Param):
    """Round knob with value text in the middle, indicator mark on the body,
    and an LED arc around it that lights up to the current value's angle."""
    min: int = 0
    max: int = 127
    default: int = 0
    display_factor: float = 0
    unit: str = ""
    labels: list[str] = field(default_factory=list)
    default_cc: int | None = field(default=None, kw_only=True)

    def to_dict(self) -> dict:
        d = super().to_dict()
        d.update({"min": self.min, "max": self.max, "default": self.default})
        if self.labels:
            d["labels"] = self.labels
        if self.display_factor:
            d["display_factor"] = self.display_factor
        if self.unit:
            d["unit"] = self.unit
        if self.default_cc is not None:
            d["default_cc"] = self.default_cc
        return d


@dataclass
class Fader(Param):
    """Mixer-strip fader with metallic thumb and tick feedback."""
    min: int = 0
    max: int = 127
    default: int = 0
    vertical: bool = False
    display_format: str = ""  # Python format string, e.g. "{:.1f} Hz" with display_factor
    display_factor: float = 0  # if >0, thumb shows value*factor formatted by display_format
    default_cc: int | None = field(default=None, kw_only=True)

    def to_dict(self) -> dict:
        d = super().to_dict()
        d.update({"min": self.min, "max": self.max, "default": self.default,
                  "vertical": self.vertical})
        if self.display_factor:
            d["display_factor"] = self.display_factor
        if self.display_format:
            d["display_format"] = self.display_format
        if self.default_cc is not None:
            d["default_cc"] = self.default_cc
        return d


@dataclass
class Radio(Param):
    """Tap-to-select pill buttons."""
    options: list[str] = field(default_factory=list)
    default: str = ""
    default_cc: int | None = field(default=None, kw_only=True)

    def to_dict(self) -> dict:
        d = super().to_dict()
        d.update({"options": self.options, "default": self.default})
        if self.default_cc is not None:
            d["default_cc"] = self.default_cc
        return d


@dataclass
class StepEditor(Param):
    """Grid of steps with on/off dots and mini-wheel note offsets."""
    length_param: str = ""  # Wheel/Radio param name that controls step count
    default_length: int = 16
    default_on: bool = False  # default on/off state for new steps
    # Optional sibling-param name holding per-slot MIDI note numbers
    # (or None per slot). When set, the StepEditor renders the note
    # name (e.g. C4) under each step — used by the Arpeggiator's
    # `programmed` pattern mode to show what's loaded into each slot.
    slot_notes_param: str | None = None
    # Override mode (used by the Euclidean plugin). Each cell stores a
    # `state` of "default" / "on" / "accent" / "off" and the head tap
    # cycles those four values. The "default" state defers to a
    # sibling per-step boolean array (see `algo_underlay_param`) that
    # tells the user what the algorithm would do, so the override is
    # additive on top of the generator rather than a complete pattern.
    override_mode: bool = False
    algo_underlay_param: str | None = None

    def to_dict(self) -> dict:
        d = super().to_dict()
        d.update({"length_param": self.length_param, "default_length": self.default_length,
                  "default_on": self.default_on})
        if self.slot_notes_param:
            d["slot_notes_param"] = self.slot_notes_param
        if self.override_mode:
            d["override_mode"] = True
        if self.algo_underlay_param:
            d["algo_underlay_param"] = self.algo_underlay_param
        return d


@dataclass
class CurveEditor(Param):
    """128-point draw-on-canvas curve with presets."""

    def to_dict(self) -> dict:
        return super().to_dict()


@dataclass
class NoteSelect(Param):
    """Wheel with MIDI note names (C-2 to G8)."""
    default: int = 60  # Middle C
    learnable: bool = True  # show a MIDI Learn button below the wheel
    default_cc: int | None = field(default=None, kw_only=True)

    def to_dict(self) -> dict:
        d = super().to_dict()
        d["default"] = self.default
        d["learnable"] = self.learnable
        if self.default_cc is not None:
            d["default_cc"] = self.default_cc
        return d


@dataclass
class CCSelect(Param):
    """Wheel of CC numbers (Off, CC 0..127) with an inline MIDI-Learn
    button. Learn captures the next incoming CC from the midi-activity
    stream. Value -1 = unbound ("Off"); 0..127 = CC number."""
    default: int = -1  # Off / unbound
    learnable: bool = True

    def to_dict(self) -> dict:
        d = super().to_dict()
        d["default"] = self.default
        d["learnable"] = self.learnable
        return d


@dataclass
class ChannelSelect(Param):
    """Wheel for MIDI channel 1-16. Set `allow_any=True` to add a
    leading "Any" tick at value 0 — used by channel filters where 0
    means "accept all channels". Plugins reading the value should
    treat 0 as "no filter" and otherwise subtract 1 for the ALSA
    0-based channel index."""
    default: int = 1
    allow_any: bool = False

    def to_dict(self) -> dict:
        d = super().to_dict()
        d["default"] = self.default
        if self.allow_any:
            d["allow_any"] = True
        return d


@dataclass
class Button(Param):
    """Rubber push button with colored LED indicator. Boolean value.

    Two modes:
      - Latching (default, `trigger=False`): click flips value. LED follows
        value. Off/On text shown.
      - Trigger (`trigger=True`): click always sends True. LED flashes
        for ≥100 ms regardless, then follows value (server is expected
        to reset value to False after handling, broadcast back via SSE).
        No Off/On text. Used for one-shot fire actions (Panic, Drop pad).
    """
    default: bool = False
    color: str = "green"  # LED color: green, yellow, red, blue
    trigger: bool = False  # momentary fire-mode if True
    mini: bool = False  # half-height variant for dense edit panels
    default_cc: int | None = field(default=None, kw_only=True)

    def to_dict(self) -> dict:
        d = super().to_dict()
        d.update({"default": self.default, "color": self.color,
                  "trigger": self.trigger})
        if self.mini:
            d["mini"] = True
        if self.default_cc is not None:
            d["default_cc"] = self.default_cc
        return d


@dataclass
class Display(Param):
    """Inline display output placeholder — references a display_output by name."""
    display_name: str = ""  # name of the display_output to render here

    def to_dict(self) -> dict:
        d = super().to_dict()
        d["display_name"] = self.display_name
        return d


@dataclass
class PatternStrip(Param):
    """End-of-play-surface bank selector. Renders a row of `count`
    tappable buttons; the int param at `name` holds the active
    index. Tap to switch; long-press opens a Paste-from-current /
    Reset-to-default menu — same shape as the Tracker's pattern
    row. `count` defaults to 8 to line up with the slot_bank
    helper. `slots_param` names the sibling list-of-dicts param
    that stores per-slot snapshots; `cmd_param` names the sibling
    that receives `{slot, mode}` payloads from the long-press menu
    — see `raspimidihub.slot_bank` for the snapshot / load / clone
    / clear mechanics."""
    count: int = 8
    default: int = 0
    slots_param: str = ""
    cmd_param: str = ""

    def to_dict(self) -> dict:
        d = super().to_dict()
        d["count"] = self.count
        d["default"] = self.default
        if self.slots_param:
            d["slots_param"] = self.slots_param
        if self.cmd_param:
            d["cmd_param"] = self.cmd_param
        return d


@dataclass
class Group:
    """Titled section grouping related params. `config_only=True`
    hides the entire group (title + children) from a play surface —
    use it when every child is config-only and you don't want an
    empty title leaking through to the play view."""
    title: str
    children: list = field(default_factory=list)
    cols: int | None = None  # override default 4-col grid for this group's inline row
    config_only: bool = False
    play_only: bool = False  # mirror of config_only — hide the whole group from device-detail
    # Same shape as Param.visible_when — (param_name, value_or_list).
    # When set, the whole group (title + children) hides if the named
    # param's current value doesn't match.
    visible_when: tuple | None = None

    def to_dict(self) -> dict:
        d = {
            "type": "group",
            "title": self.title,
            "children": [c.to_dict() for c in self.children],
        }
        if self.cols is not None:
            d["cols"] = self.cols
        if self.config_only:
            d["config_only"] = True
        if self.play_only:
            d["play_only"] = True
        if self.visible_when:
            d["visible_when"] = {"param": self.visible_when[0], "value": self.visible_when[1]}
        return d


@dataclass
class DropButtonRow(Param):
    """Row of N quarter-width snapshot buttons with per-button mode.

    Replaces DropPad on the §5 Controller plugins. Each button:
      - long-press → capture current state into THIS button's snapshot
      - short-press →
          mode=immediately: fire snapshot now
          mode=bar / 4bar: schedule fire at next bar / 4-bar boundary
      - second short-press while scheduled → cancel
    Only one drop on the controller can be `scheduled` at a time;
    scheduling on any button cancels the others' schedules.

    Wire format: the param's value is an action signal of shape
    `{"button_id": 0..N-1, "action": "fire" | "capture" | "cancel"}`.
    Server resets to `{"action": "idle"}` after handling. The actual
    per-button state (idle / captured / scheduled / firing), labels,
    modes, snapshots, and the controller-wide schedule reference live
    in sibling auxiliary params (see ControllerBase setup).
    """
    count: int = 4
    default: dict = field(default_factory=lambda: {"action": "idle"})
    # Names of sibling params that hold per-button auxiliary state.
    # The frontend reads these to render labels, modes, captured flags
    # and the currently-scheduled button + progress.
    states_param: str | None = None       # dict[str(id) -> 'idle'|'captured'|'scheduled'|'firing']
    snapshots_param: str | None = None    # dict[str(id) -> {cell_name: value}]
    modes_param: str | None = None        # dict[str(id) -> 'immediately'|'bar'|'4bar']
    labels_param: str | None = None       # dict[str(id) -> str (display name)]
    schedule_param: str | None = None     # {button_id, set_at_tick, fire_at_tick, progress}|null
    # New per-button toggles + note-trigger (Phase 5 polish).
    sync_param: str | None = None         # dict[str(id) -> bool] — quantize to bar grid (default true)
    fade_param: str | None = None         # dict[str(id) -> bool] — interpolate cells press→fire instead of hard-snap
    notes_param: str | None = None        # dict[str(id) -> int|null] — incoming-note number that fires this button
    note_press_param: str | None = None   # dict[str(id) -> bool] — trigger-note currently held (drives press-fill animation)

    def to_dict(self) -> dict:
        d = super().to_dict()
        d["count"] = self.count
        for attr in ("states_param", "snapshots_param", "modes_param",
                     "labels_param", "schedule_param", "sync_param",
                     "fade_param", "notes_param", "note_press_param"):
            v = getattr(self, attr)
            if v:
                d[attr] = v
        return d


@dataclass
class XYPad(Param):
    """Square pad with a draggable dot. Two-axis value stored as
    `{"x": int, "y": int}`. Used inside LayoutGrid templates as a touch-
    friendly dual-CC controller cell."""
    min: int = 0
    max: int = 127
    default_x: int = 64
    default_y: int = 64

    def to_dict(self) -> dict:
        d = super().to_dict()
        d.update({"min": self.min, "max": self.max,
                  "default_x": self.default_x, "default_y": self.default_y})
        return d


@dataclass
class CartesianGrid(Param):
    """2D grid of on/off/accent cells, each carrying a per-cell semitone
    offset (mini-wheel). The value is a flat **row-major** list of
    ``{on, accent, offset}`` dicts, fixed `cols`-wide (16 cells for the
    default 4×4). The rendered + played sub-grid is ``side × side``
    where `side` is ``sizes[size_param]`` — shrinking the grid keeps the
    top-left cells, so cell identity (and stored offsets) survive a
    resize. `playhead_param` names a sibling int param holding the flat
    index (``y*cols + x``) of the cell currently under the X-playhead;
    the renderer reads it to highlight the moving cell.

    Cell head tap-cycles off → on → accent → off (same as the plain
    StepEditor). The Cartesian plugin's Fill writes only the `offset`
    field, leaving on/accent untouched."""
    cols: int = 4                 # fixed storage width
    default_on: bool = True
    size_param: str = ""          # Wheel param; index → sizes[index] = side
    sizes: list = field(default_factory=lambda: [2, 3, 4])
    playhead_param: str = ""

    def to_dict(self) -> dict:
        d = super().to_dict()
        d.update({"cols": self.cols, "default_on": self.default_on,
                  "sizes": self.sizes})
        if self.size_param:
            d["size_param"] = self.size_param
        if self.playhead_param:
            d["playhead_param"] = self.playhead_param
        return d


@dataclass
class LayoutCell:
    """One positioned cell in a LayoutGrid: a Param + (col, row, span).

    Optional `channel` + `cc` declare the cell's default MIDI binding —
    used by Controller plugins. Channel is 0-based internally (matches
    ALSA seq); the UI displays 1-based. For XY pad cells the X axis
    uses (channel, cc) and the Y axis uses (channel_y, cc_y); when
    channel_y is None the Y axis falls back to the X channel. The user
    can override any of the four via the LayoutGrid's `bindings_param`
    dict at runtime.

    XY-pad-only spring fields: `spring_force` (0..127, 0 = no spring,
    127 = very fast snap-back) and `spring_home` ("bottom_left" or
    "center") drive a client-side animation that returns the dot to
    home on touch release. Purely a UI behaviour — the value updates
    flow through the same onChange → PATCH path as a manual drag.
    """
    param: Param
    col: int  # 1-based column
    row: int  # 1-based row
    span_cols: int = 1
    span_rows: int = 1
    channel: int | None = None    # 0-based default MIDI channel (X axis on XY)
    cc: int | None = None         # default CC number (0-127); X axis on XY pads
    channel_y: int | None = None  # XY-pad-only: default Y-axis channel (None = same as X)
    cc_y: int | None = None       # XY-pad-only: default Y-axis CC (0-127)
    spring_force: int = 0         # XY-pad-only: 0 = off, 1..127 = spring strength
    spring_home: str = "bottom_left"  # XY-pad-only: "bottom_left" or "center"


class StructuralParam:
    """Marker base for "structural" param entries — items that appear
    in a plugin's `params` list but do NOT carry a value of their own.
    Their `name` is not tracked in `_param_values`; the data they
    govern lives in sibling auxiliary params they point to via
    `*_param` attributes.

    Subclasses override `inner_params()` to expose any nested real
    Params they hold (e.g. LayoutGrid's cell params), and ship a
    `to_dict()` matching their `type` discriminator on the wire.

    Plugin authors can subclass StructuralParam in their own plugin
    file when they need a custom container shape — `plugin_api.py`
    walks every structural param generically through `inner_params()`
    + the `*_param` attribute sweep in `schema_param_keys`, so no
    central registry is needed.
    """

    def inner_params(self) -> list["Param"]:
        """Return any inner Params this container holds. Default empty
        — value-less wrappers whose data lives entirely in sibling
        `*_param` entries return [] here. LayoutGrid overrides to
        return its cells' params."""
        return []


@dataclass
class LayoutGrid(StructuralParam):
    """Fixed-position grid of cells (Knob / Fader / Button / XYPad).

    Used by the §5 Controller plugin templates. Each cell declares its
    (col, row) and optional span, so an XYPad can claim 2×2 while
    surrounding knobs are 1×1. Cells render via the existing renderParam
    dispatcher — LayoutGrid is a structural container, not a value-
    holding param.

    `labels_param` / `bindings_param`: optional names of sibling
    params holding per-cell user overrides — these ARE server-stored
    (so renames + rebinds sync across browsers via SSE).
    """
    name: str
    label: str
    cols: int = 8
    rows: int = 4
    cells: list = field(default_factory=list)  # list[LayoutCell]
    labels_param: str | None = None
    bindings_param: str | None = None

    def to_dict(self) -> dict:
        d = {
            "type": "layoutgrid",
            "name": self.name,
            "label": self.label,
            "cols": self.cols,
            "rows": self.rows,
            "cells": [
                {
                    "col": c.col, "row": c.row,
                    "span_cols": c.span_cols, "span_rows": c.span_rows,
                    "param": c.param.to_dict(),
                    **({"channel": c.channel} if c.channel is not None else {}),
                    **({"cc": c.cc} if c.cc is not None else {}),
                    **({"channel_y": c.channel_y} if c.channel_y is not None else {}),
                    **({"cc_y": c.cc_y} if c.cc_y is not None else {}),
                    **({"spring_force": c.spring_force} if c.spring_force else {}),
                    **({"spring_home": c.spring_home} if c.spring_home != "bottom_left" else {}),
                }
                for c in self.cells
            ],
        }
        if self.labels_param:
            d["labels_param"] = self.labels_param
        if self.bindings_param:
            d["bindings_param"] = self.bindings_param
        return d

    def inner_params(self) -> list[Param]:
        return [c.param for c in self.cells]


# ---------------------------------------------------------------------------
# Param serialization helpers
# ---------------------------------------------------------------------------

def params_to_dicts(params: list) -> list[dict]:
    """Serialize a params list to JSON-friendly dicts."""
    return [p.to_dict() for p in params]


def get_all_params(params: list) -> list[Param]:
    """Flatten params list, extracting leaf Params from Groups and
    StructuralParam containers (LayoutGrid + any plugin-specific
    container shapes registered via StructuralParam)."""
    result = []
    for p in params:
        if isinstance(p, Group):
            result.extend(get_all_params(p.children))
        elif isinstance(p, StructuralParam):
            # Inner_params() returns [] for value-less structural
            # wrappers whose data lives in sibling *_param entries;
            # those are picked up by schema_param_keys' aux sweep,
            # not here.
            result.extend(get_all_params(p.inner_params()))
        elif isinstance(p, Param):
            result.append(p)
    return result


def schema_param_keys(params: list) -> set[str]:
    """Return every key the schema declares as a valid `_param_values`
    entry. Used by `PluginBase._tidy_param_values()` to drop stranded
    keys carried over from older plugin versions.

    Collects:
      - Every `Param.name` (top-level + Group children + inside any
        StructuralParam container).
      - Every auxiliary-pointer attribute (any string attr ending in
        `_param`, e.g. `labels_param`, `bindings_param`,
        `states_param`, `snapshots_param`, `modes_param`,
        `schedule_param`, `length_param`, …) — these point at sibling
        param names like `cell_labels`, `drop_states`, etc.
      - Recursively into Group.children / StructuralParam.inner_params().
    The generic `*_param` walk means new auxiliary patterns added on
    future Param subclasses are picked up automatically without needing
    to update this list."""
    keys: set[str] = set()

    def collect_aux(p) -> None:
        for attr_name in dir(p):
            if not attr_name.endswith("_param") or attr_name.startswith("_"):
                continue
            try:
                val = getattr(p, attr_name)
            except AttributeError:
                continue
            if isinstance(val, str) and val:
                keys.add(val)

    def walk(items: list) -> None:
        for p in items:
            if isinstance(p, Group):
                walk(p.children)
                continue
            if isinstance(p, StructuralParam):
                # Container — `name` is not value-bearing; data lives
                # in the *_param siblings (picked up by collect_aux)
                # and / or in inner_params (recursed into).
                collect_aux(p)
                walk(p.inner_params())
                continue
            if isinstance(p, Param):
                if p.name:
                    keys.add(p.name)
                collect_aux(p)
    walk(params)
    return keys


def get_defaults(params: list) -> dict[str, Any]:
    """Extract default values from all params."""
    defaults = {}
    for p in get_all_params(params):
        if isinstance(p, StepEditor):
            length = p.default_length
            if p.override_mode:
                defaults[p.name] = [{"state": "default", "offset": 0}
                                    for _ in range(length)]
            else:
                defaults[p.name] = [{"on": p.default_on, "offset": 0}
                                    for _ in range(length)]
        elif isinstance(p, CurveEditor):
            defaults[p.name] = list(range(128))  # linear by default
        elif isinstance(p, XYPad):
            defaults[p.name] = {"x": p.default_x, "y": p.default_y}
        elif isinstance(p, CartesianGrid):
            n = p.cols * p.cols
            defaults[p.name] = [{"on": p.default_on, "offset": 0}
                                for _ in range(n)]
        elif hasattr(p, "default"):
            defaults[p.name] = p.default
    return defaults


# Param types eligible for user-bindable MIDI CC. The popup UI on the
# frontend also gates by `default_cc` presence in the manifest — but the
# backend side of the bind / learn / dispatch loop trusts only this set.
BINDABLE_PARAM_TYPES = (Wheel, Knob, Fader, Radio, NoteSelect, Button)


def get_default_cc_map(params: list) -> dict[str, dict]:
    """Seed map for PluginBase.cc_map: walks params and emits an entry
    for every bindable param that declares a `default_cc`. Channel is
    None (= any channel) to match the channel-blind behaviour of the
    old class-level cc_inputs dict.

    Returned shape: `{param_name: {"ch": None, "cc": int}}`. Params
    without a `default_cc` get no entry (the user can still bind them
    via the popup; that adds the entry at edit time)."""
    seed: dict[str, dict] = {}
    for p in get_all_params(params):
        if isinstance(p, BINDABLE_PARAM_TYPES):
            dc = getattr(p, "default_cc", None)
            if dc is not None:
                seed[p.name] = {"ch": None, "cc": int(dc)}
    return seed


# ---------------------------------------------------------------------------
# PluginBase — all plugins inherit from this
# ---------------------------------------------------------------------------

class PluginBase:
    """Base class for RaspiMIDIHub plugins.

    Subclass this, set NAME/DESCRIPTION/params, and implement event handlers.
    The framework calls handlers on the plugin's own thread.
    Output methods (send_*) are injected by the host before on_start().
    """

    # --- Metadata (override in subclass) ---
    NAME: str = "Unnamed Plugin"
    DESCRIPTION: str = ""  # short one-liner for plugin browser
    HELP: str = ""  # longer help text with examples, shown via ? button
    AUTHOR: str = ""
    VERSION: str = "1.0"

    # --- Parameter declarations (override in subclass) ---
    params: list = []

    # --- CC I/O declarations ---
    # Outgoing CCs the plugin may emit. Documentary — surfaced in the
    # device-detail header. Incoming CC bindings are user-editable per
    # instance via `cc_map` (see __init__); declare per-param defaults
    # on the Wheel / Knob / Fader / Radio / Button with `default_cc=`.
    cc_outputs: list[int] = []

    # --- Human-readable I/O descriptions ---
    inputs: list[str] = []
    outputs: list[str] = []

    # --- Clock ---
    clock_divisions: list[str] = []  # e.g. ["1/8", "1/16"]
    # True only for plugins that GENERATE clock from scratch (Master Clock).
    # When True, the plugin's emitted CLOCK / START / CONTINUE / STOP feeds
    # the global ClockBus so that bus-following plugins (Arpeggiator, CC LFO,
    # MIDI Delay) can sync to it. Default False — clock-processing plugins
    # like Clock Divider must not feed the bus or they'd pollute the
    # system's tempo perception with their own divided output.
    feeds_clock_bus: bool = False

    # --- Hi-res input (FSD-09) ---
    # Opt-in: when True (and the system is MIDI 2.0 capable), on_note_on
    # velocity and on_cc value arrive as FLOAT MIDI units (0.0-127.0)
    # carrying the full controller resolution. 7-bit sources still
    # deliver exact integers (as floats), so int-based math keeps
    # working; plugins that never opt in keep plain ints forever (D3).
    wants_hires_input: bool = False

    # --- Surface kind ---
    # Which top-level UI panel this plugin's instances appear in:
    #   None         — matrix-only plugin (default)
    #   "controller" — fullscreen play surface in /controller
    #   "play"       — fullscreen play surface in /play (sequencers)
    # The /plugins/instances API echoes this back to the frontend as
    # `kind`, replacing the old startswith("controller_") prefix filter.
    SURFACE_KIND: str | None = None

    # --- Display outputs (declared in subclass, framework renders read-only) ---
    # Each entry: {"name": str, "type": "meter"|"text", "label": str, "min": 0, "max": 127}
    display_outputs: list[dict] = []

    def __init__(self):
        self._param_values: dict[str, Any] = {}
        self._display_values: dict[str, Any] = {}
        # User-bindable MIDI CC mapping, per-instance. Seeded from each
        # param's `default_cc` declaration with `ch=None` (any channel);
        # config-restore overlays the user's saved bindings on top.
        # Shape: {param_name: {"ch": int | None, "cc": int | None}}.
        # `cc=None` is a "cleared" entry — kept around so the seed
        # default doesn't reappear after a reboot.
        self.cc_map: dict[str, dict] = get_default_cc_map(type(self).params)
        # Param names whose changes should NOT mark the routing state
        # dirty. Used by Controller plugins so live-play motion (fader
        # / knob / XY positions, drop-button transient states like
        # fire / cancel signals) doesn't paint the bottom-nav Routing
        # asterisk red — only edits to cell bindings, labels, drop
        # button settings, theme, etc. are config and worth flagging.
        # Empty for ordinary plugins; ControllerBase populates it in
        # on_start from its own LayoutGrid + drop-state names.
        self.transient_params: set[str] = set()
        # True only while the host is replaying a saved config
        # (restore_instances) onto this instance. Not a user edit:
        # param-side side effects that would re-record live values
        # into a pattern bank (slot_bank.record_edit) must no-op for
        # the duration — the bank already carries the saved values,
        # and the replay order can differ from the save order.
        self._restoring_params = False
        # Injected by host:
        self._send_note_on = None
        self._send_note_off = None
        self._send_cc = None
        self._send_pitchbend = None
        self._send_aftertouch = None
        self._send_poly_aftertouch = None
        self._send_program_change = None
        self._send_clock = None
        self._send_start = None
        self._send_stop = None
        self._send_continue = None
        # Scheduled-event hooks. Set by the host alongside the immediate
        # send_* counterparts. Plugins use these to land MIDI at exact
        # future moments (drop snapshots ahead of the bar boundary,
        # arpeggiator notes pre-scheduled, MIDI Delay echoes, etc.) —
        # ALSA's queue dispatches at the right tick regardless of
        # Python latency. None means the host couldn't allocate a queue
        # for this instance; plugins should fall back to immediate sends.
        self._send_cc_at = None
        self._send_note_on_at = None
        self._send_note_off_at = None
        self._send_pitchbend_at = None
        self._send_aftertouch_at = None
        self._send_poly_aftertouch_at = None
        self._send_program_change_at = None
        self._send_clock_at = None
        self._cancel_scheduled = None
        # Bulk SysEx output. Set by the host; the SysEx Sender plugin
        # uses this to stream a user-uploaded .syx file out the OUT port.
        # Returns the byte count actually transmitted.
        self._send_sysex = None
        self._notify_param_change = None  # callback to notify UI of param update
        self._notify_display = None  # callback to push display updates to UI

    # --- Current param values ---

    def get_param(self, name: str) -> Any:
        """Get current value of a parameter."""
        return self._param_values.get(name)

    def set_param(self, name: str, value: Any, persist: bool = True) -> None:
        """Update a parameter value from inside the plugin and push the
        change to the UI via SSE. Use this for trigger-style buttons that
        reset their value after firing (e.g. Panic, Drop pad).

        `persist=False` is a *quiet* write: the value still updates and
        still broadcasts over SSE (so the display follows), but it does
        NOT mark the routing config dirty and does NOT invalidate the
        autosave encode cache. Used for pure pattern *selection* (stem
        launches, Switch-mode taps) — moving the live pointer/mirror
        without changing saveable content, so a live set triggers no
        asterisk and no autosave churn. The value stays serialized, so
        a deliberate Save still records the active pattern."""
        self._param_values[name] = value
        if self._notify_param_change:
            try:
                self._notify_param_change(name, value, persist)
            except Exception:
                pass

    # --- Display output (push live state to UI) ---

    def set_display(self, name: str, value: Any) -> None:
        """Update a display output value. Pushed to UI via SSE."""
        self._display_values[name] = value
        if self._notify_display:
            try:
                self._notify_display(name, value)
            except Exception:
                pass

    # --- Event handlers (override in subclass) ---

    def on_note_on(self, channel: int, note: int, velocity: int) -> None:
        pass

    def on_note_off(self, channel: int, note: int) -> None:
        pass

    def on_cc(self, channel: int, cc: int, value: int) -> None:
        pass

    def on_transport_start(self) -> None:
        """MIDI Start received — reset to beginning."""
        pass

    def on_transport_stop(self) -> None:
        """MIDI Stop received."""
        pass

    def on_transport_continue(self) -> None:
        """MIDI Continue received — resume without resetting position."""
        pass

    # Source-routed clock callbacks (delivered when CLOCK / START / CONTINUE
    # / STOP arrives at *this plugin's IN port* via the matrix). Use these
    # instead of the global ClockBus when you need per-source clock — e.g.
    # a Clock Divider that should only tick from clock actually wired to
    # it, not from any clock the engine happens to see.

    def on_clock(self) -> None:
        """A MIDI Clock (24 PPQ) arrived on this plugin's IN port."""
        pass

    def on_clock_start(self) -> None:
        """A MIDI Start arrived on this plugin's IN port."""
        pass

    def on_clock_continue(self) -> None:
        """A MIDI Continue arrived on this plugin's IN port."""
        pass

    def on_clock_stop(self) -> None:
        """A MIDI Stop arrived on this plugin's IN port."""
        pass

    def on_tick(self, division: str) -> None:
        pass

    def on_aftertouch(self, channel: int, value: int) -> None:
        pass

    def on_poly_aftertouch(self, channel: int, note: int, value: int) -> None:
        """Polyphonic aftertouch for one note (MIDI 1.0 status 0xA0 /
        MIDI 2.0 poly pressure). `value` is int 0-127, or float MIDI
        units when the plugin declares `wants_hires_input`."""
        pass

    def on_pitchbend(self, channel: int, value: int) -> None:
        pass

    def on_program_change(self, channel: int, program: int) -> None:
        pass

    def on_param_change(self, name: str, value: Any) -> None:
        pass

    def on_start(self) -> None:
        pass

    def on_stop(self) -> None:
        pass

    def tidy_param_values(self) -> list[str]:
        """Drop entries from self._param_values whose key isn't declared
        by the current schema. Removes stranded state from older plugin
        versions so the next config save doesn't carry it forward.

        Returns the list of keys removed (empty when nothing was
        stranded). Called by the plugin host after on_start, so
        subclasses' setdefault calls run BEFORE we strip — anything
        the schema doesn't declare is genuinely stranded.

        Subclasses normally don't override this; the helper is
        schema-driven (`schema_param_keys`) and so handles whatever
        param mix they declare automatically."""
        valid = schema_param_keys(type(self).params)
        dropped = [k for k in self._param_values if k not in valid]
        for k in dropped:
            del self._param_values[k]
        return dropped

    def panic(self) -> None:
        """Release all internal state so the plugin stops producing notes.

        Called by the global Panic action. Override in plugins that hold
        internal note state (Hold, Arp, Chord Generator, Note-to-CC toggle)
        to silence any sustaining output. Default is a no-op — stateless
        plugins (Transpose, CC LFO, etc.) don't need to do anything.
        """
        pass

    # --- Output methods (call from handlers to send MIDI out) ---

    def send_note_on(self, channel: int, note: int, velocity: int) -> None:
        if self._send_note_on:
            self._send_note_on(channel, note, velocity)

    def send_note_off(self, channel: int, note: int) -> None:
        if self._send_note_off:
            self._send_note_off(channel, note)

    def send_cc(self, channel: int, cc: int, value: int) -> None:
        if self._send_cc:
            self._send_cc(channel, cc, value)

    def send_pitchbend(self, channel: int, value: int) -> None:
        if self._send_pitchbend:
            self._send_pitchbend(channel, value)

    def send_aftertouch(self, channel: int, value: int) -> None:
        if self._send_aftertouch:
            self._send_aftertouch(channel, value)

    def send_poly_aftertouch(self, channel: int, note: int, value: int) -> None:
        if self._send_poly_aftertouch:
            self._send_poly_aftertouch(channel, note, value)

    def send_program_change(self, channel: int, program: int) -> None:
        if self._send_program_change:
            self._send_program_change(channel, program)

    def send_clock(self) -> None:
        """Send MIDI Clock tick (24 PPQ)."""
        if self._send_clock:
            self._send_clock()

    def send_sysex(self, payload: bytes) -> int:
        """Stream a complete SysEx message out the OUT port. Bytes
        are chunked + paced inside the host so old synths' input
        buffers don't overrun. Returns bytes transmitted (0 if no
        host hook is wired)."""
        if self._send_sysex:
            return self._send_sysex(payload)
        return 0

    def send_start(self) -> None:
        """Send MIDI Start (transport)."""
        if self._send_start:
            self._send_start()

    def send_stop(self) -> None:
        """Send MIDI Stop (transport)."""
        if self._send_stop:
            self._send_stop()

    def send_continue(self) -> None:
        """Send MIDI Continue (transport)."""
        if self._send_continue:
            self._send_continue()

    # --- Scheduled-event API (ALSA queue) ---
    # Call these to land an event at an exact monotonic-time moment in
    # the future. `tag` is 1..255 (0 = no tag); pass the same tag value
    # to cancel_scheduled() to remove all pending events with that tag.
    # Falls back to immediate sends if the host couldn't allocate a queue.

    def send_cc_at(self, when_monotonic: float, channel: int, cc: int,
                   value: int, tag: int = 0) -> None:
        if self._send_cc_at:
            self._send_cc_at(when_monotonic, channel, cc, value, tag)
        elif self._send_cc:
            self._send_cc(channel, cc, value)

    def send_note_on_at(self, when_monotonic: float, channel: int, note: int,
                        velocity: int, tag: int = 0) -> None:
        if self._send_note_on_at:
            self._send_note_on_at(when_monotonic, channel, note, velocity, tag)
        elif self._send_note_on:
            self._send_note_on(channel, note, velocity)

    def send_note_off_at(self, when_monotonic: float, channel: int, note: int,
                         tag: int = 0) -> None:
        if self._send_note_off_at:
            self._send_note_off_at(when_monotonic, channel, note, tag)
        elif self._send_note_off:
            self._send_note_off(channel, note)

    def send_clock_at(self, when_monotonic: float, tag: int = 0) -> None:
        if self._send_clock_at:
            self._send_clock_at(when_monotonic, tag)
        elif self._send_clock:
            self._send_clock()

    def send_pitchbend_at(self, when_monotonic: float, channel: int,
                          value: int, tag: int = 0) -> None:
        if self._send_pitchbend_at:
            self._send_pitchbend_at(when_monotonic, channel, value, tag)
        elif self._send_pitchbend:
            self._send_pitchbend(channel, value)

    def send_aftertouch_at(self, when_monotonic: float, channel: int,
                           value: int, tag: int = 0) -> None:
        if self._send_aftertouch_at:
            self._send_aftertouch_at(when_monotonic, channel, value, tag)
        elif self._send_aftertouch:
            self._send_aftertouch(channel, value)

    def send_poly_aftertouch_at(self, when_monotonic: float, channel: int,
                                note: int, value: int, tag: int = 0) -> None:
        if self._send_poly_aftertouch_at:
            self._send_poly_aftertouch_at(when_monotonic, channel, note,
                                          value, tag)
        elif self._send_poly_aftertouch:
            self._send_poly_aftertouch(channel, note, value)

    def send_program_change_at(self, when_monotonic: float, channel: int,
                               program: int, tag: int = 0) -> None:
        if self._send_program_change_at:
            self._send_program_change_at(when_monotonic, channel, program, tag)
        elif self._send_program_change:
            self._send_program_change(channel, program)

    def cancel_scheduled(self, tag: int) -> None:
        """Remove all pending queued events tagged `tag` from this plugin's
        ALSA output queue."""
        if self._cancel_scheduled:
            self._cancel_scheduled(tag)

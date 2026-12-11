"""Shared test helpers for RaspiMIDIHub."""

import os
import sys

# Add src and plugins to path
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, os.path.join(ROOT, "plugins"))

from raspimidihub.alsa_seq import (  # noqa: E402  (sys.path setup above must run first)
    MidiEventType,
    SndSeqEvent,
)
from raspimidihub.plugin_api import PluginBase, get_defaults  # noqa: E402


def make_event(
    ev_type: int,
    channel: int = 0,
    note: int = 60,
    velocity: int = 100,
    cc: int = 0,
    value: int = 0,
    src_client: int = 1,
    src_port: int = 0,
    dst_client: int = 128,
    dst_port: int = 0,
) -> SndSeqEvent:
    """Build a SndSeqEvent ctypes struct for testing."""
    ev = SndSeqEvent()
    ev.type = ev_type
    ev.source.client = src_client
    ev.source.port = src_port
    ev.dest.client = dst_client
    ev.dest.port = dst_port

    if ev_type in (MidiEventType.NOTEON, MidiEventType.NOTEOFF,
                   MidiEventType.KEYPRESS):
        ev.data.note.channel = channel
        ev.data.note.note = note
        ev.data.note.velocity = velocity
    elif ev_type in (MidiEventType.CONTROLLER, MidiEventType.PITCHBEND,
                     MidiEventType.PGMCHANGE):
        ev.data.control.channel = channel
        ev.data.control.param = cc
        ev.data.control.value = value

    return ev


class PluginHarness:
    """Test harness that wraps a plugin with send callback collectors."""

    def __init__(self, plugin: PluginBase):
        self.plugin = plugin
        self.sent: list[tuple] = []

        plugin._send_note_on = lambda ch, n, v: self.sent.append(("note_on", ch, n, v))
        plugin._send_note_off = lambda ch, n: self.sent.append(("note_off", ch, n))
        plugin._send_cc = lambda ch, cc, v: self.sent.append(("cc", ch, cc, v))
        plugin._send_pitchbend = lambda ch, v: self.sent.append(("pitchbend", ch, v))
        plugin._send_aftertouch = lambda ch, v: self.sent.append(("aftertouch", ch, v))
        plugin._send_poly_aftertouch = lambda ch, n, v: \
            self.sent.append(("poly_aftertouch", ch, n, v))
        plugin._send_program_change = lambda ch, p: self.sent.append(("program_change", ch, p))
        plugin._send_clock = lambda: self.sent.append(("clock",))
        plugin._send_start = lambda: self.sent.append(("start",))
        plugin._send_stop = lambda: self.sent.append(("stop",))
        plugin._send_continue = lambda: self.sent.append(("continue",))
        plugin._send_sysex = lambda payload: (
            self.sent.append(("sysex", bytes(payload))) or len(payload))

        self.scheduled: list[tuple] = []
        plugin._send_note_on_at = lambda when, ch, n, v, tag=0: \
            self.scheduled.append(("note_on", when, ch, n, v, tag))
        plugin._send_note_off_at = lambda when, ch, n, tag=0: \
            self.scheduled.append(("note_off", when, ch, n, tag))
        plugin._send_cc_at = lambda when, ch, cc, v, tag=0: \
            self.scheduled.append(("cc", when, ch, cc, v, tag))
        plugin._send_pitchbend_at = lambda when, ch, v, tag=0: \
            self.scheduled.append(("pitchbend", when, ch, v, tag))
        plugin._send_aftertouch_at = lambda when, ch, v, tag=0: \
            self.scheduled.append(("aftertouch", when, ch, v, tag))
        plugin._send_poly_aftertouch_at = lambda when, ch, n, v, tag=0: \
            self.scheduled.append(("poly_aftertouch", when, ch, n, v, tag))
        plugin._send_program_change_at = lambda when, ch, p, tag=0: \
            self.scheduled.append(("program_change", when, ch, p, tag))
        plugin._send_clock_at = lambda when, tag=0: \
            self.scheduled.append(("clock", when, tag))
        self.cancelled_tags: list[int] = []
        plugin._cancel_scheduled = lambda tag: self.cancelled_tags.append(tag)

        plugin._notify_param_change = lambda iid, name, val: None
        plugin._notify_display = lambda name, val: None

    def clear(self):
        self.sent.clear()
        self.scheduled.clear()
        self.cancelled_tags.clear()

    @property
    def note_ons(self) -> list[tuple]:
        return [e[1:] for e in self.sent if e[0] == "note_on"]

    @property
    def note_offs(self) -> list[tuple]:
        return [e[1:] for e in self.sent if e[0] == "note_off"]

    @property
    def ccs(self) -> list[tuple]:
        return [e[1:] for e in self.sent if e[0] == "cc"]


def make_plugin(plugin_class):
    """Create a plugin instance with defaults and a test harness."""
    plugin = plugin_class()
    plugin._param_values = get_defaults(plugin_class.params)
    harness = PluginHarness(plugin)
    # Call on_start to initialize internal state (like _active, _lock, etc.)
    plugin.on_start()
    harness.clear()  # discard any output from on_start
    return plugin, harness

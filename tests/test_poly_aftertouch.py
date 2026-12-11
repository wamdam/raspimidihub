"""Polyphonic aftertouch (MIDI 1.0 status 0xA0 / MIDI 2.0 poly pressure)
end to end: plugin host dispatch (legacy event + UMP shim, int and
hi-res), plugin API senders, and the hi-res UMP output path."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from raspimidihub import midi_scale as ms
from raspimidihub import ump
from raspimidihub.alsa_seq import MidiEventType, SndSeqEvent
from raspimidihub.plugin_api import PluginBase
from raspimidihub.plugin_host.alsa_client import PluginAlsaClient
from raspimidihub.plugin_host.host import PluginHost


class _Capture(PluginBase):
    NAME = "PolyCapture"
    params = []

    def __init__(self):
        super().__init__()
        self.events = []

    def on_poly_aftertouch(self, channel, note, value):
        self.events.append((channel, note, value))


class _HiresCapture(_Capture):
    wants_hires_input = True


def _dispatch(plugin, ev):
    host = PluginHost()
    inst = SimpleNamespace(id="x", name="x", plugin=plugin)
    host._cc_to_param = MagicMock()
    host._dispatch_event(inst, ev, MidiEventType)
    return host


def _keypress_event(channel, note, value):
    ev = SndSeqEvent()
    ev.type = MidiEventType.KEYPRESS
    ev.data.note.channel = channel
    ev.data.note.note = note
    ev.data.note.velocity = value
    return ev


# --- Dispatch: legacy MIDI 1.0 event ---

def test_legacy_keypress_dispatches_int():
    p = _Capture()
    _dispatch(p, _keypress_event(3, 62, 55))
    assert p.events == [(3, 62, 55)]


# --- Dispatch: MIDI 2.0 source via the monitor shim ---

def test_ump_poly_pressure_lattice_value_reads_as_int():
    # A value on the 7-bit lattice (e.g. a kernel-upscaled 1.0 device)
    # reads back as the exact int — no plugin opted in, no hires.
    p = _Capture()
    w = ump.poly_pressure(0, 2, 62, ms.scale_up(55, 7, 32))
    ev = ump.to_monitor_shim(ump.decode(w), 1, 0, 2, 0, hires=False)
    assert ev.type == MidiEventType.KEYPRESS
    _dispatch(p, ev)
    assert p.events == [(2, 62, 55)]


def test_hires_plugin_gets_float_midi_units():
    p = _HiresCapture()
    w = ump.poly_pressure(0, 0, 62, ms.from_midi_units(64.5))
    ev = ump.to_monitor_shim(ump.decode(w), 1, 0, 2, 0, hires=True)
    _dispatch(p, ev)
    ch, note, val = p.events[0]
    assert (ch, note) == (0, 62)
    assert val == pytest.approx(64.5, abs=1e-3)


def test_hires_plugin_lattice_snap_is_exact():
    p = _HiresCapture()
    w = ump.poly_pressure(0, 0, 62, ms.scale_up(55, 7, 32))
    ev = ump.to_monitor_shim(ump.decode(w), 1, 0, 2, 0, hires=True)
    _dispatch(p, ev)
    assert p.events == [(0, 62, 55.0)]


# --- Plugin API senders ---

def test_send_poly_aftertouch_via_hook():
    p = _Capture()
    sent = []
    p._send_poly_aftertouch = lambda ch, n, v: sent.append((ch, n, v))
    p.send_poly_aftertouch(1, 60, 42)
    assert sent == [(1, 60, 42)]


def test_send_poly_aftertouch_noop_without_hook():
    p = _Capture()
    p.send_poly_aftertouch(0, 60, 42)  # must not raise


def test_send_poly_aftertouch_at_falls_back_to_immediate():
    p = _Capture()
    sent = []
    p._send_poly_aftertouch = lambda ch, n, v: sent.append((ch, n, v))
    p.send_poly_aftertouch_at(123.0, 1, 60, 42)  # no _at hook wired
    assert sent == [(1, 60, 42)]


def test_send_poly_aftertouch_at_via_hook():
    p = _Capture()
    sched = []
    p._send_poly_aftertouch_at = lambda when, ch, n, v, tag=0: \
        sched.append((when, ch, n, v, tag))
    p.send_poly_aftertouch_at(123.0, 1, 60, 42, tag=7)
    assert sched == [(123.0, 1, 60, 42, 7)]


# --- Hi-res output path (plugin client on a MIDI 2.0 kernel) ---

def _v2_client():
    c = PluginAlsaClient.__new__(PluginAlsaClient)
    c._midi_version = 2
    c._rate_window = []
    c._client_id = 130
    c._out_port = 1
    c._handle = None  # mock lib ignores it
    c._alsa = __import__("raspimidihub.alsa_seq", fromlist=["x"])
    c._send_ump_words = MagicMock()
    return c


def test_float_pressure_goes_out_as_ump_on_v2_client():
    c = _v2_client()
    c.send_event(MidiEventType.KEYPRESS, channel=3, note=62, velocity=64.5)
    m = ump.decode(c._send_ump_words.call_args[0][0])
    assert m.kind == "poly_pressure"
    assert (m.channel, m.note) == (3, 62)
    assert m.value == ms.lattice_interp(64.5)
    assert (m.value >> 25) == 64  # 1.0 receivers see the legacy floor


def test_int_pressure_keeps_classic_path():
    c = _v2_client()
    c.send_event(MidiEventType.KEYPRESS, channel=0, note=60, velocity=100)
    c._send_ump_words.assert_not_called()
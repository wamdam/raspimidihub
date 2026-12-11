"""Regression test for issue #7: CC32 + Program Change back-to-back.

Drives the real _BleDevice._alsa_read_loop with a scripted ALSA event
stream and a fake GATT characteristic, and asserts what leaves the
bridge: a Bank Select (CC32) immediately followed by a Program Change
must go out as ONE BLE-MIDI packet / ONE GATT write. The pre-fix loop
sent one single-message packet per event — two back-to-back writes,
which the Zoom BTA-1 dropped (the PC after the CC32 was lost).

The test is written against the interface that exists in BOTH the
pre-fix and the post-fix code, so it can be run against the old code
to demonstrate that it catches the bug: there the loop issues TWO
writes and this test fails.
"""

import asyncio
import contextlib
import select

from raspimidihub.ble_midi_bridge import _BleDevice, parse_ble_midi


class _ScriptedAlsa:
    """AlsaSeq stand-in: replays scripted events, then None. fileno()
    is only ever fed to select.select, which the test patches out."""

    def __init__(self, events):
        self._events = list(events)

    def fileno(self):
        return 0

    def read_event(self):
        return self._events.pop(0) if self._events else None


class _FakeChar:
    """org.bluez.GattCharacteristic1 stand-in: records every write."""

    def __init__(self):
        self.writes: list[bytes] = []
        self.first_write = asyncio.Event()

    async def call_write_value(self, value, options):
        self.writes.append(bytes(value))
        self.first_write.set()


def _mk_event(midi_type, dest_port, channel=0, value=0, param=0):
    from raspimidihub.alsa_seq import MidiEventType, SndSeqEvent
    member = MidiEventType[midi_type] if isinstance(midi_type, str) else midi_type
    ev = SndSeqEvent()
    ev.type = int(member)
    ev.dest.port = dest_port
    ev.data.control.channel = channel
    ev.data.control.param = param
    ev.data.control.value = value
    return ev


async def _run_read_loop(dev, grace: float = 0.1):
    """Run dev._alsa_read_loop until it has written once, give it a
    grace window to issue any further writes, then stop it. Returns
    every packet the fake GATT characteristic received."""
    char = dev._char_iface
    dev._running = True
    task = asyncio.ensure_future(dev._alsa_read_loop())
    try:
        await asyncio.wait_for(char.first_write.wait(), timeout=2.0)
        await asyncio.sleep(grace)
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
    return char.writes


async def test_cc32_then_pc_is_one_gatt_write(monkeypatch):
    """Issue #7: the exact reported sequence — CC32 (Bank Select LSB)
    then Program Change, back-to-back — must leave the bridge as ONE
    BLE-MIDI packet containing both messages, in order."""
    # select.select always reports the (fake) fd readable; the loop's
    # polling plumbing is not what the fix changed.
    monkeypatch.setattr(select, "select",
                        lambda r, w, x, t: (r, [], []))

    dev = _BleDevice("AA:BB:CC:DD:EE:FF", "Zoom BTA-1")
    dev._in_port = 3
    dev._alsa = _ScriptedAlsa([
        _mk_event("CONTROLLER", 3, channel=0, param=32, value=25),  # CC32=25
        _mk_event("PGMCHANGE", 3, channel=0, value=3),              # PC 3
    ])
    dev._char_iface = _FakeChar()

    writes = await _run_read_loop(dev)

    assert len(writes) == 1, (
        f"expected the CC32+PC pair in ONE GATT write, got {len(writes)}: "
        f"{writes!r} — separate back-to-back writes are exactly what "
        f"issue #7 dropped on the Zoom BTA-1")
    msgs = parse_ble_midi(writes[0])
    assert [m[1] for m in msgs] == [[0xB0, 32, 25], [0xC0, 3]]

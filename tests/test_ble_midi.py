"""Tests for BLE-MIDI packet parser and encoder."""

from raspimidihub.ble_midi_bridge import (
    encode_ble_midi,
    encode_ble_midi_batch,
    parse_ble_midi,
)


class TestParsBleMidi:
    def test_note_on(self):
        """Standard Note On: header + timestamp + status + note + velocity."""
        packet = bytes([0x80, 0x80, 0x90, 0x3C, 0x64])  # ts=0, NoteOn ch0 note60 vel100
        msgs = parse_ble_midi(packet)
        assert len(msgs) == 1
        ts, midi = msgs[0]
        assert midi == [0x90, 0x3C, 0x64]

    def test_note_off(self):
        packet = bytes([0x80, 0x80, 0x80, 0x3C, 0x00])  # NoteOff ch0 note60
        msgs = parse_ble_midi(packet)
        assert len(msgs) == 1
        assert msgs[0][1] == [0x80, 0x3C, 0x00]

    def test_cc(self):
        packet = bytes([0x80, 0x80, 0xB0, 0x07, 0x64])  # CC ch0 cc7 val100
        msgs = parse_ble_midi(packet)
        assert len(msgs) == 1
        assert msgs[0][1] == [0xB0, 0x07, 0x64]

    def test_program_change(self):
        """Program Change has only 1 data byte."""
        packet = bytes([0x80, 0x80, 0xC0, 0x05])  # PC ch0 program5
        msgs = parse_ble_midi(packet)
        assert len(msgs) == 1
        assert msgs[0][1] == [0xC0, 0x05]

    def test_pitch_bend(self):
        packet = bytes([0x80, 0x80, 0xE0, 0x00, 0x40])  # PitchBend center
        msgs = parse_ble_midi(packet)
        assert len(msgs) == 1
        assert msgs[0][1] == [0xE0, 0x00, 0x40]

    def test_timestamp_decoding(self):
        """Verify 13-bit timestamp extraction."""
        # ts_high = 0x02 (bits 12-7), ts_low = 0x10 (bits 6-0)
        # timestamp = (2 << 7) | 16 = 272
        packet = bytes([0x80 | 0x02, 0x80 | 0x10, 0x90, 0x3C, 0x64])
        msgs = parse_ble_midi(packet)
        assert len(msgs) == 1
        assert msgs[0][0] == 272

    def test_multiple_messages(self):
        """Two messages in one packet (each with its own timestamp byte)."""
        packet = bytes([
            0x80,             # header (ts_high=0)
            0x80, 0x90, 0x3C, 0x64,  # ts=0, NoteOn C4 vel100
            0x80, 0x80, 0x3C, 0x00,  # ts=0, NoteOff C4 (running status for NoteOff)
        ])
        msgs = parse_ble_midi(packet)
        assert len(msgs) >= 1  # At least the first message

    def test_empty_packet(self):
        assert parse_ble_midi(b"") == []
        assert parse_ble_midi(bytes([0x80])) == []
        assert parse_ble_midi(bytes([0x80, 0x80])) == []

    def test_invalid_header(self):
        """Header without bit 7 set is invalid."""
        assert parse_ble_midi(bytes([0x00, 0x80, 0x90, 0x3C, 0x64])) == []


class TestEncodeBleMidi:
    def test_note_on(self):
        packet = encode_ble_midi([0x90, 0x3C, 0x64], timestamp_ms=0)
        assert packet[0] == 0x80  # header
        assert packet[1] == 0x80  # ts_low = 0
        assert packet[2:] == bytes([0x90, 0x3C, 0x64])

    def test_with_timestamp(self):
        packet = encode_ble_midi([0x90, 0x3C, 0x64], timestamp_ms=272)
        ts_high = (272 >> 7) & 0x3F  # 2
        ts_low = 272 & 0x7F          # 16
        assert packet[0] == 0x80 | ts_high
        assert packet[1] == 0x80 | ts_low

    def test_roundtrip(self):
        """Encode then parse should return original MIDI bytes."""
        original = [0xB0, 0x07, 0x64]  # CC ch0 cc7 val100
        packet = encode_ble_midi(original, timestamp_ms=100)
        msgs = parse_ble_midi(packet)
        assert len(msgs) == 1
        assert msgs[0][1] == original


class TestEncodeBleMidiBatch:
    """Multi-message packet packing (issue #7 fix)."""

    def test_cc32_then_program_change_one_packet(self):
        """The issue-#7 scenario: Bank Select LSB + Program Change
        arriving together ride in ONE packet, order preserved."""
        items = [(0, [0xB0, 0x20, 0x19]),   # CC32 = 25, ch0
                 (1, [0xC0, 0x03])]          # Program Change 3
        packets = encode_ble_midi_batch(items)
        assert len(packets) == 1
        msgs = parse_ble_midi(packets[0])
        assert [(m[0], m[1]) for m in msgs] == [
            (0, [0xB0, 0x20, 0x19]), (1, [0xC0, 0x03])]

    def test_window_split(self):
        """Messages in different 128 ms timestamp windows go into
        different packets (the header carries only the upper bits)."""
        items = [(127, [0xC0, 0x01]), (128, [0xC0, 0x02])]
        packets = encode_ble_midi_batch(items)
        assert len(packets) == 2
        assert parse_ble_midi(packets[0])[0] == (127, [0xC0, 0x01])
        assert parse_ble_midi(packets[1])[0] == (128, [0xC0, 0x02])

    def test_payload_split_preserves_order(self):
        """max_payload bounds each packet; across packets the message
        order and content survive the round trip."""
        items = [(0, [0xB0, 0x07, i & 0x7F]) for i in range(10)]
        packets = encode_ble_midi_batch(items, max_payload=10)
        assert all(len(p) <= 10 for p in packets)
        flat = [m[1] for p in packets for m in parse_ble_midi(p)]
        assert flat == [it[1] for it in items]

    def test_empty(self):
        assert encode_ble_midi_batch([]) == []

    def test_single_message_matches_single_encoder(self):
        """A one-message batch is byte-identical to encode_ble_midi."""
        items = [(272, [0x90, 0x3C, 0x64])]
        assert encode_ble_midi_batch(items) == [
            encode_ble_midi([0x90, 0x3C, 0x64], 272)]

    def test_oversized_single_message_not_dropped(self):
        """A first message larger than max_payload still gets its own
        packet — never dropped, never an infinite loop."""
        items = [(0, [0xF0] + list(range(1, 30)) + [0xF7])]  # 31 bytes
        packets = encode_ble_midi_batch(items, max_payload=10)
        assert len(packets) == 1
        assert len(packets[0]) > 10


class _StubAlsa:
    """Minimal AlsaSeq stand-in: replays queued events, then None."""

    def __init__(self, events):
        self._events = list(events)

    def read_event(self):
        return self._events.pop(0) if self._events else None


def _mk_event(midi_type, dest_port, channel=0, note=0, value=0, param=0):
    from raspimidihub.alsa_seq import MidiEventType, SndSeqEvent
    member = MidiEventType[midi_type] if isinstance(midi_type, str) else midi_type
    ev = SndSeqEvent()
    ev.type = int(member)
    ev.dest.port = dest_port
    ev.data.note.channel = channel
    ev.data.note.note = note
    ev.data.note.velocity = value
    ev.data.control.channel = channel
    ev.data.control.param = param
    ev.data.control.value = value
    return ev


class TestDrainInPort:
    """The drain-and-pack path of the BLE read loop (issue #7 fix)."""

    def test_back_to_back_cc32_and_pc_pack_together(self):
        from raspimidihub.ble_midi_bridge import _BleDevice

        dev = _BleDevice("AA:BB:CC:DD:EE:FF", "Zoom BTA-1")
        dev._in_port = 3
        dev._alsa = _StubAlsa([
            _mk_event("CONTROLLER", 3, channel=0, param=32, value=25),
            _mk_event("PGMCHANGE", 3, channel=0, value=3),
        ])
        batch = dev._drain_in_port()
        assert [m for _ts, m in batch] == [[0xB0, 32, 25], [0xC0, 3]]
        # timestamps are non-negative ms deltas within one window
        assert all(0 <= ts < 128 for ts, _m in batch)
        packets = encode_ble_midi_batch(batch, max_payload=20)
        assert len(packets) == 1  # ONE GATT write for the pair
        msgs = parse_ble_midi(packets[0])
        assert [m[1] for m in msgs] == [[0xB0, 32, 25], [0xC0, 3]]

    def test_events_on_other_ports_filtered(self):
        from raspimidihub.ble_midi_bridge import _BleDevice

        dev = _BleDevice("AA:BB:CC:DD:EE:FF", "Zoom BTA-1")
        dev._in_port = 3
        dev._alsa = _StubAlsa([
            _mk_event("PGMCHANGE", 99, value=3),  # wrong port — skip
            _mk_event("PGMCHANGE", 3, value=3),
        ])
        batch = dev._drain_in_port()
        assert [m for _ts, m in batch] == [[0xC0, 3]]

    def test_drain_cap_bounds_the_pass(self):
        from raspimidihub.ble_midi_bridge import _DRAIN_MAX_EVENTS, _BleDevice

        dev = _BleDevice("AA:BB:CC:DD:EE:FF", "Zoom BTA-1")
        dev._in_port = 3
        dev._alsa = _StubAlsa([
            _mk_event("PGMCHANGE", 3, value=i & 0x7F)
            for i in range(_DRAIN_MAX_EVENTS + 10)
        ])
        batch = dev._drain_in_port()
        assert len(batch) == _DRAIN_MAX_EVENTS
        # the remainder stays queued for the next pass
        assert len(dev._alsa._events) == 10

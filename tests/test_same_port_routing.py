"""Cross-port routing on multi-port devices (one ALSA client, many ports).

Bug: loop prevention keyed on the ALSA client id, so every port of a
multi-port device (CME U6MIDI Pro, MIDIFACE 8x8, ...) was treated as
"the same device" and all port→port cells were blocked — including
legitimate cross-port routes like DIN IN 1 → DIN OUT 2. Only a port
routed to ITSELF (same client + same port) is a true feedback loop.
"""

from unittest.mock import MagicMock

from raspimidihub.alsa_seq import MidiDevice, MidiPort
from raspimidihub.midi_engine import Connection, MidiEngine


def _u6():
    """A CME U6MIDI Pro shape: one client, three bidirectional ports."""
    return MidiDevice(client_id=10, name="CME U6MIDI Pro", ports=[
        MidiPort(port_id=i, name=f"U6MIDI Pro p{i + 1}",
                 is_input=True, is_output=True)
        for i in range(3)])


def _dgx():
    """A classic USB synth shape: one client, in-only port 0 +
    out-only port 1 (two unidirectional ports)."""
    return MidiDevice(client_id=20, name="YAMAHA DGX-505", ports=[
        MidiPort(port_id=0, name="MIDI IN", is_input=True, is_output=False),
        MidiPort(port_id=1, name="MIDI OUT", is_input=False, is_output=True)])


def _make_engine(devices):
    engine = MidiEngine()
    engine._seq = MagicMock()
    engine._devices = devices
    return engine


def _no_self_port(conns):
    for c in conns:
        assert not (c.src_client == c.dst_client
                    and c.src_port == c.dst_port), \
            f"port routed to itself: {c.src_client}:{c.src_port} -> {c.dst_client}:{c.dst_port}"


class TestConnectAll:
    def test_cross_port_same_client_is_connected(self):
        """U6 p1→p2 & co. must be routed: 3x3 minus the 3 self-ports."""
        engine = _make_engine([_u6(), _dgx()])
        conns = engine.connect_all()

        u6_cross = {c for c in conns
                    if c.src_client == 10 and c.dst_client == 10}
        assert len(u6_cross) == 6
        # The reporter's exact route, EMX → U6 DIN IN 1 → U6 DIN OUT 2.
        assert Connection(10, 0, 10, 1) in u6_cross
        _no_self_port(conns)

    def test_cross_device_still_connected(self):
        engine = _make_engine([_u6(), _dgx()])
        conns = engine.connect_all()
        # U6 (3 in) -> DGX (1 out) and DGX (1 in) -> U6 (3 out)
        assert Connection(10, 0, 20, 1) in conns
        assert Connection(20, 0, 10, 2) in conns
        _no_self_port(conns)

    def test_unidirectional_same_client_ports_may_route(self):
        """DGX MIDI IN → DGX MIDI OUT is one client, different ports —
        a legitimate pass-through, not a loop."""
        engine = _make_engine([_dgx()])
        conns = engine.connect_all()
        assert conns == {Connection(20, 0, 20, 1)}


class TestDefaultRoutingAll:
    """apply_saved_config's default_routing="all" path must honour the
    same port-level exclusion as connect_all."""

    def _engine(self, devices):
        engine = _make_engine(devices)
        # apply_saved_config re-scans; keep the test hermetic.
        engine.scan_devices = lambda: None
        registry = MagicMock()
        registry.get_by_client.return_value = None
        engine._device_registry = registry

        class Config:
            default_routing = "all"
            connections = []
            disconnected = []

        engine._config = Config()
        return engine

    def test_cross_port_same_client(self):
        engine = self._engine([_u6(), _dgx()])
        engine.apply_saved_config()

        u6_cross = {c for c in engine._connections
                    if c.src_client == 10 and c.dst_client == 10}
        assert len(u6_cross) == 6
        assert Connection(10, 0, 10, 1) in u6_cross
        _no_self_port(engine._connections)

    def test_unidirectional_same_client_ports(self):
        engine = self._engine([_dgx()])
        engine.apply_saved_config()
        assert engine._connections == {Connection(20, 0, 20, 1)}

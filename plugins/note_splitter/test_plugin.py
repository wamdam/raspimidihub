"""Tests for NoteSplitter plugin."""

from helpers import make_plugin

from note_splitter import NoteSplitter


class TestNoteSplitter:
    def test_below_split(self):
        p, h = make_plugin(NoteSplitter)
        p._param_values["split_point"] = 60
        p._param_values["lower_ch"] = 1
        p._param_values["lower_transpose"] = 0
        p.on_note_on(0, 48, 100)
        assert h.note_ons == [(0, 48, 100)]

    def test_above_split(self):
        p, h = make_plugin(NoteSplitter)
        p._param_values["split_point"] = 60
        p._param_values["upper_ch"] = 2
        p._param_values["upper_transpose"] = 0
        p.on_note_on(0, 72, 100)
        assert h.note_ons[0][0] == 1  # channel 2 = index 1

    def test_transpose(self):
        p, h = make_plugin(NoteSplitter)
        p._param_values["split_point"] = 60
        p._param_values["lower_ch"] = 1
        p._param_values["lower_transpose"] = 12
        p.on_note_on(0, 48, 100)
        assert h.note_ons[0][1] == 60

    def test_transpose_boundary(self):
        p, h = make_plugin(NoteSplitter)
        p._param_values["split_point"] = 60
        p._param_values["lower_ch"] = 1
        p._param_values["lower_transpose"] = 48
        p.on_note_on(0, 50, 100)  # 50 + 48 = 98, ok
        assert len(h.note_ons) >= 1

    def test_poly_aftertouch_routing(self):
        p, h = make_plugin(NoteSplitter)
        p._param_values["split_point"] = 60
        p._param_values["lower_ch"] = 1
        p._param_values["upper_ch"] = 2
        p.on_poly_aftertouch(0, 48, 80)  # lower zone -> ch 1 (index 0)
        p.on_poly_aftertouch(0, 72, 60)  # upper zone -> ch 2 (index 1)
        assert h.sent == [("poly_aftertouch", 0, 48, 80),
                          ("poly_aftertouch", 1, 72, 60)]

    def test_poly_aftertouch_transposed_with_zone(self):
        p, h = make_plugin(NoteSplitter)
        p._param_values["split_point"] = 60
        p._param_values["lower_ch"] = 1
        p._param_values["lower_transpose"] = -12
        p.on_poly_aftertouch(0, 48, 80)  # 48 - 12 = 36
        assert h.sent == [("poly_aftertouch", 0, 36, 80)]

    def test_poly_aftertouch_out_of_range_dropped(self):
        p, h = make_plugin(NoteSplitter)
        p._param_values["split_point"] = 60
        p._param_values["upper_ch"] = 2
        p._param_values["upper_transpose"] = 48
        p.on_poly_aftertouch(0, 90, 80)  # 90 + 48 = 138 > 127 -> dropped
        assert h.sent == []

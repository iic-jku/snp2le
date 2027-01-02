# SPDX-FileCopyrightText: 2026 Simon Dorrer
# SPDX-License-Identifier: Apache-2.0
"""test_gui_fit_range.py - the Fit range (GHz) control, headless.

The fields hold the band the model is fitted to, in GHz, and are seeded from the loaded
file so they are never empty: what is on screen is what the fit sees.  Whatever they hold
must reach ConverterState.  These tests drive the real MainWindow offscreen
(QT_QPA_PLATFORM=offscreen), so they run in CI without a display.  Run with: pytest -q
"""
import os
import sys
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np
import pytest
import skrf

QtWidgets = pytest.importorskip("PySide6.QtWidgets")

from snp2le.core.state import ConverterState            # noqa: E402
from snp2le.gui.main_window import MainWindow           # noqa: E402


_TIMEOUT = 60.0                     # generous: a fit on a slow CI box is still a fit


def _settle(window, timeout=_TIMEOUT):
    """Pump the event loop until no conversion is running.

    Conversions run on a worker thread (see gui/fit_runner.py), so `_res` only holds
    this call's result once the finished handler has run.  Same helper as the one in
    test_gui_fit_progress.py."""
    app = QtWidgets.QApplication.instance()
    deadline = time.time() + timeout
    while time.time() < deadline:
        app.processEvents()
        if not window._fit.busy():
            app.processEvents()             # let the finished handler run
            return window
        time.sleep(0.01)
    raise AssertionError("the conversion never finished")


@pytest.fixture(scope="module")
def win():
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    w = MainWindow()
    _settle(w)
    yield w
    w.close()
    app.processEvents()


@pytest.fixture()
def top(win):
    """The top bar with the bundled example loaded, restored after every test."""
    win.on_reset()
    _settle(win)
    yield win.top
    win.on_reset()
    _settle(win)


def _enter(top, f_min=None, f_max=None):
    if f_min is not None:
        top.f_min.setText(f_min)
    if f_max is not None:
        top.f_max.setText(f_max)
    top.f_min.editingFinished.emit()


def test_the_fields_start_at_the_loaded_file_s_own_span(win, top):
    """Fresh window: the band on screen is the file's full range, which is what the fit
    uses, so nothing is hidden behind an empty field."""
    assert (top.f_min.text(), top.f_max.text()) == ("120", "200")
    assert top.values()["f_min"] == float(win.net.f[0])
    assert top.values()["f_max"] == float(win.net.f[-1])
    assert not win._res.band_limited                   # the full file, as before
    assert len(win._res.freq) == len(win.net.f)


def test_a_plain_number_is_read_as_ghz(win, top):
    _enter(top, "140", "170")
    win._pull()
    assert (win.state.f_min, win.state.f_max) == (140e9, 170e9)
    win.recompute()
    _settle(win)
    assert win._res.band_limited
    assert win._res.freq[0] == 140e9 and win._res.freq[-1] == 170e9


def test_a_typed_unit_or_decimal_comma_is_accepted(top):
    """The unit is in the label, but typing it anyway must not be an error, and a decimal
    comma reads like a decimal point (as in the passivity-ceiling field)."""
    for entry, want in (("150 GHz", 150e9), ("150GHz", 150e9), ("155g", 155e9),
                        ("142,5", 142.5e9), ("142.5", 142.5e9)):
        _enter(top, entry)
        assert top.values()["f_min"] == want, entry
        assert top.f_min.text() == f"{want / 1e9:g}", entry     # normalised on the way in


def test_text_that_is_not_a_number_keeps_the_last_good_value(top):
    _enter(top, "140")
    _enter(top, "banana")
    assert top.values()["f_min"] == 140e9
    assert top.f_min.property("error")


def test_clearing_a_field_leaves_that_side_open(win, top):
    _enter(top, "")
    win._pull()
    assert win.state.f_min is None
    win.recompute()
    _settle(win)
    assert win._res.freq[0] == win.net.f[0]            # follows the data again


def test_loading_another_file_seeds_that_file_s_span(win, top, tmp_path):
    """A band from the previous file would not even overlap the new one, so the fields
    follow the file rather than the other way round."""
    _enter(top, "140", "170")
    stem = str(tmp_path / "low")
    f = skrf.Frequency(1, 20, 40, "ghz")
    skrf.Network(frequency=f, s=0.1 * np.ones((40, 2, 2)), z0=50).write_touchstone(
        stem, form="ri")
    from snp2le.core import io
    win.net = io.load_touchstone(stem + ".s2p")
    win._seed_band()
    win.recompute()
    _settle(win)
    assert (top.f_min.text(), top.f_max.text()) == ("1", "20")
    assert win._res.ok and not win._res.band_limited


def test_a_design_s_band_survives_a_load(win, top):
    """An explicit band in a design file wins, and a design that carries none is filled
    from the loaded file rather than left empty."""
    win.state = ConverterState.from_json('{"mode": "universal", "f_min": 1.4e11}')
    top.set_values(win.state)
    win._seed_band(keep=True)
    assert (top.f_min.text(), top.f_max.text()) == ("140", "200")
    assert top.values()["f_min"] == 1.4e11

    win.state = ConverterState.from_json('{"mode": "universal"}')
    top.set_values(win.state)
    win._seed_band(keep=True)
    assert (top.f_min.text(), top.f_max.text()) == ("120", "200")


def test_the_displayed_rounding_never_crops_the_fit(win, top):
    """The field shows a rounded GHz number while the stored value keeps the file's own
    edge, so a file whose first sample is not a round GHz keeps every point."""
    f = skrf.Frequency(0.10000001, 19.99999987, 33, "ghz")
    win.net = skrf.Network(frequency=f, s=0.1 * np.ones((33, 2, 2)), z0=50)
    win._seed_band()
    win.recompute()
    _settle(win)
    assert top.f_min.text() == "0.1" and top.f_max.text() == "20"
    assert top.values()["f_min"] == float(win.net.f[0])
    assert len(win._res.freq) == 33 and not win._res.band_limited

    _enter(top, None, "15")                            # edit only the stop field
    win._pull()
    win.recompute()
    _settle(win)
    assert win.state.f_min == float(win.net.f[0])      # the untouched side stays exact
    assert win._res.freq[0] == win.net.f[0]


def test_the_dc_pin_box_reaches_the_state(win, top):
    """Ticked by default, universal mode only, greyed for a structure, ticked again by
    Reset, and a design that cleared it opens with it cleared."""
    assert top.dc_pin.isChecked() and top.dc_pin.isEnabled()
    top.dc_pin.setChecked(False)
    win._pull()
    assert win.state.dc_pin is False and top.values()["dc_pin"] is False
    top.mode.setCurrentIndex(top.mode.findData("structure"))
    assert not top.dc_pin.isEnabled()
    win.on_reset()
    _settle(win)
    assert top.dc_pin.isChecked() and win.state.dc_pin is True
    top.set_values(ConverterState(dc_pin=False))
    assert not top.dc_pin.isChecked()


def test_a_file_with_a_0_hz_sample_shows_where_the_fit_starts():
    """The fit drops the 0 Hz sample, so the band starts at the first sample above it, and
    that is what the field shows.  A 0 there read as open and left the field empty."""
    import os
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        "snp2le", "examples", "ind_d20_w7_sp3_nw1_r10_ihp-sg13g2.s2p")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    w = MainWindow(path)
    try:
        _settle(w)
        f0, f1 = w.net.f[0], w.net.f[1]
        shown, want = w.top.f_min.text(), w.top._ghz_text(f1)
        f_min, limited, pin = w.state.f_min, w._res.band_limited, w._res.dc_pin
    finally:
        w.close()
        app.processEvents()
    assert f0 == 0 and shown == want != ""
    assert f_min == f1 and not limited
    assert pin is not None and pin.ok


def test_a_design_with_its_own_dc_pin_settings_names_them_until_reset(tmp_path, monkeypatch):
    """The window has no control for the pin's corner and island leak, so the message line
    names those a loaded design set, also after a control changes, and Reset clears them."""
    coil = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        "snp2le", "examples", "ind_d20_w7_sp3_nw1_r10_ihp-sg13g2.s2p")
    design = tmp_path / "design.json"
    design.write_text(ConverterState(source_path=coil, max_order=6, dc_pin_fc=1e3,
                                     dc_island_leak=1e-6).to_json())
    monkeypatch.setattr(QtWidgets.QFileDialog, "getOpenFileName",
                        lambda *a, **k: (str(design), ""))
    named = ("Non-default settings: corner 1 kHz (default 160 Hz), "
             "island leak 1e-06 S (default 0 S)")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    w = MainWindow(coil)

    def settle():                       # also through the debounce a control change starts
        deadline = time.time() + _TIMEOUT
        while _settle(w)._timer.isActive() or w._fit.busy():
            assert time.time() < deadline, "the debounce never fired"
            app.processEvents()
            time.sleep(0.01)
        return w.design.msg_lbl.text()

    try:
        settle()
        w.on_load_design()
        loaded = settle()
        w.top.order.setValue(8)
        changed = settle()
        w.on_reset()
        reset = settle()
    finally:
        w.close()
        app.processEvents()
    assert named in loaded and named in changed
    assert "DC pinned" in reset and "Non-default" not in reset


def test_a_design_with_a_fixed_order_ticks_the_box_until_reset(tmp_path, monkeypatch):
    """Loading it ticks Fixed order, Max order then sets the order, and Reset unticks the box
    and goes back to the search."""
    wpd = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                       "snp2le", "examples", "wpd_ihp-sg13g2.s3p")
    design = tmp_path / "design.json"
    design.write_text(ConverterState(source_path=wpd, max_order=8, fixed_order=True).to_json())
    monkeypatch.setattr(QtWidgets.QFileDialog, "getOpenFileName",
                        lambda *a, **k: (str(design), ""))
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    w = MainWindow(wpd)

    def settle():                       # also through the debounce a control change starts
        deadline = time.time() + _TIMEOUT
        while _settle(w)._timer.isActive() or w._fit.busy():
            assert time.time() < deadline, "the debounce never fired"
            app.processEvents()
            time.sleep(0.01)
        return w.design.msg_lbl.text()

    try:
        settle()
        w.on_load_design()
        loaded = settle()
        ticked = w.top.fixed_order.isChecked()
        w.top.order.setValue(10)
        changed = settle()
        w.on_reset()
        reset = settle()
    finally:
        w.close()
        app.processEvents()
    assert ticked and "fixed order: fitted at model order 8" in loaded
    assert "fixed order: fitted at model order 10" in changed
    assert "fixed order" not in reset and not w.top.fixed_order.isChecked()


def test_a_design_whose_pin_value_is_no_number_is_refused(win, tmp_path, monkeypatch):
    """true would read as a 1 Hz corner, so the Load failed dialog names the field and the
    window keeps the state it had."""
    design = tmp_path / "design.json"
    design.write_text('{"mode": "universal", "max_order": 9, "dc_pin_fc": true}')
    monkeypatch.setattr(QtWidgets.QFileDialog, "getOpenFileName",
                        lambda *a, **k: (str(design), ""))
    warned = []
    monkeypatch.setattr(QtWidgets.QMessageBox, "warning",
                        lambda *a, **k: warned.append(a[2]))
    before = win.state.to_json()
    win.on_load_design()
    assert warned and "dc_pin_fc must be a number" in warned[0]
    assert win.state.to_json() == before

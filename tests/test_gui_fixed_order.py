# SPDX-FileCopyrightText: 2026 Simon Dorrer
# SPDX-License-Identifier: Apache-2.0
"""test_gui_fixed_order.py - the Fixed order control, headless.

The box is off by default, so a fresh window searches for an order up to Max order as it
always did.  Ticked, the fit runs once at exactly Max order.  The bundled Wilkinson divider
tells the two apart: its search stays at order 7 at any Max order from 9 on.
Run with: pytest -q
"""
import os
import sys
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest

QtWidgets = pytest.importorskip("PySide6.QtWidgets")

from snp2le.core.state import ConverterState            # noqa: E402
from snp2le.gui.main_window import MainWindow           # noqa: E402
from snp2le.gui.top_bar import TopBar                   # noqa: E402

_WPD = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                    "snp2le", "examples", "wpd_ihp-sg13g2.s3p")


@pytest.fixture(scope="module")
def win():
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    w = MainWindow(_WPD)
    yield w
    w.close()
    app.processEvents()


def _settle(win, timeout=60.0):
    """Pump the event loop until the conversion has finished (it runs on a worker)."""
    app = QtWidgets.QApplication.instance()
    deadline = time.time() + timeout
    while time.time() < deadline:
        app.processEvents()
        if not win._fit.busy() and not win._timer.isActive():
            app.processEvents()
            return
        time.sleep(0.01)
    raise AssertionError("the conversion never finished")


@pytest.fixture()
def top(win):
    win.top.reset_controls()
    win._pull()
    yield win.top
    win.top.reset_controls()
    win._pull()


def test_off_by_default_and_on_the_universal_page(win):
    fresh = TopBar()                                     # no Reset has touched this one
    assert not fresh.fixed_order.isChecked()
    assert fresh.values()["fixed_order"] is False
    assert fresh.fixed_order.parent() is fresh.uni_page  # hidden with the universal page


def test_loading_a_design_and_reset_stay_silent(win):
    """A control that emits in the middle of set_values makes the window pull the controls
    not yet set into the design being loaded, which loses its later fields."""
    bar, emitted = TopBar(), []
    bar.changed.connect(lambda: emitted.append(1))
    bar.set_values(ConverterState(max_order=11, fixed_order=True, enforce_passivity=False,
                                  thermal_noise=True, dc_pin=False))
    assert bar.fixed_order.isChecked() and not emitted
    bar.reset_controls()
    assert not bar.fixed_order.isChecked() and not emitted
    bar.fixed_order.setChecked(True)                     # the counter works
    assert emitted


def test_ticking_it_fits_at_exactly_max_order(win, top):
    top.order.setValue(11)
    _settle(win)
    searched = win._res
    top.fixed_order.setChecked(True)                      # emits changed, debounced recompute
    _settle(win)
    assert win.state.fixed_order is True
    assert searched.model_order < 11 == win._res.model_order
    assert win._res.rms_error < searched.rms_error
    assert win.design.order_out.value.text().startswith("11 (")
    assert "fixed order: fitted at model order 11" in win.design.msg_lbl.text()
    top.fixed_order.setChecked(False)
    _settle(win)
    assert win._res.model_order == searched.model_order
    assert "fixed order" not in win.design.msg_lbl.text()


def test_the_option_reaches_a_saved_design_and_back(win, top):
    top.fixed_order.setChecked(True)
    win._pull()
    saved = win.state.to_json()
    top.reset_controls()
    assert not top.fixed_order.isChecked()
    top.set_values(ConverterState.from_json(saved))
    assert top.fixed_order.isChecked()
    top.set_values(ConverterState())                      # a design without it unticks it
    assert not top.fixed_order.isChecked()

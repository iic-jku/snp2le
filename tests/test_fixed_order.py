# SPDX-FileCopyrightText: 2026 Simon Dorrer
# SPDX-License-Identifier: Apache-2.0
"""test_fixed_order.py - `fixed_order`, one vector_fit at exactly `max_order` instead of the search."""
import os
import subprocess
import sys

import numpy as np
import pytest

from snp2le.core import engine, io, universal
from snp2le.core.state import ConverterState

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_EXAMPLES = os.path.join(_ROOT, "snp2le", "examples")
_WPD = os.path.join(_EXAMPLES, "wpd_ihp-sg13g2.s3p")


def _convert(name, **kw):
    res = engine.convert(ConverterState(**kw), io.load_touchstone(os.path.join(_EXAMPLES, name)))
    assert res.ok, res.error
    return res


def test_a_fixed_order_passes_the_order_the_search_stops_at():
    """The WPD's first fit meets auto_fit's target and is skimmed to order 7, at any cap."""
    search = _convert("wpd_ihp-sg13g2.s3p", max_order=11)
    fixed = _convert("wpd_ihp-sg13g2.s3p", max_order=11, fixed_order=True)
    assert search.model_order == 7 and fixed.model_order == 11
    assert fixed.passive and fixed.rms_error < search.rms_error / 5
    assert "fixed order: fitted at model order 11, without the order search" in fixed.messages
    assert not any("fixed order" in m for m in search.messages)


@pytest.mark.parametrize("order", [2, 3, 6, 8, 9, 10, 11, 12])
def test_the_model_has_the_order_asked_for(order):
    res = _convert("tline_100um_ihp-sg13g2.s2p", max_order=order, fixed_order=True,
                   enforce_passivity=False)
    assert res.model_order == order


@pytest.mark.parametrize("order, start", [(2, (0, 1)), (7, (1, 3)), (8, (0, 4)), (9, (3, 3)),
                                          (10, (2, 4)), (13, (3, 5))])
def test_the_start_is_auto_fits_up_to_order_9(order, start, monkeypatch):
    seen = []

    class Spy(universal.VectorFitting):
        def vector_fit(self, n_poles_real, n_poles_cmplx, **kw):
            seen.append((n_poles_real, n_poles_cmplx))
            return super().vector_fit(n_poles_real, n_poles_cmplx, **kw)
    monkeypatch.setattr(universal, "VectorFitting", Spy)
    universal._fixed_fit(io.without_dc(io.load_touchstone(_WPD)), order)
    assert seen == [start]


def test_the_refit_with_the_dc_point_starts_at_the_order(monkeypatch):
    """Without the convex refit the line at order 8 falls through to the 0 Hz refit."""
    calls = []
    fixed = universal._fixed_fit
    monkeypatch.setattr(universal, "_fixed_fit",
                        lambda net, order, *a: calls.append((float(net.f[0]), order))
                        or fixed(net, order, *a))
    monkeypatch.setattr(universal, "_auto_fit",
                        lambda *a, **k: pytest.fail("the order search ran"))
    _convert("tline_100um_ihp-sg13g2.s2p", max_order=8, fixed_order=True, convex_max_states=0)
    assert [order for _, order in calls] == [8, 8]          # its own enforcement may still lower it
    assert calls[0][0] > 0 and calls[1][0] == 0


def test_the_message_names_the_order_enforcement_falls_back_to():
    """Without the convex refit the coil at order 14 ends in the 0 Hz refit, reduced to order 7."""
    res = _convert("ind_d20_w7_sp3_nw1_r10_ihp-sg13g2.s2p", max_order=14, fixed_order=True,
                   convex_max_states=0)
    assert res.model_order < 14
    assert (f"fixed order: fitted at model order 14, without the order search, passivity "
            f"enforcement fell back to order {res.model_order}") in res.messages
    assert len(set(res.messages)) == len(res.messages)      # the refit's note names the refit


def test_the_message_names_the_lowest_order():
    res = _convert("tline_100um_ihp-sg13g2.s2p", max_order=1, fixed_order=True,
                   enforce_passivity=False)
    assert res.model_order == 2
    assert "fixed order: fitted at model order 2, without the order search" in res.messages


@pytest.mark.parametrize("points, order, ok", [(12, 23, True), (12, 24, False), (9, 20, False)])
def test_an_order_the_points_cannot_determine_is_refused(points, order, ok):
    """Order 20 at 9 of the WPD's points is exact there and off by 2e-2 between them."""
    net = io.without_dc(io.load_touchstone(_WPD))
    net = net[np.linspace(0, len(net.f) - 1, points).astype(int)]
    if ok:
        universal._fixed_fit(net, order)
    else:
        with pytest.raises(ValueError, match=f"{points} frequency points determine. Orders "
                                             f"above {2 * points - 1} are refused"):
            universal._fixed_fit(net, order)


def test_a_fit_that_runs_out_of_iterations_says_so(monkeypatch):
    class Short(universal.VectorFitting):
        def __init__(self, net):
            super().__init__(net)
            self.max_iterations = 3
    net, notes = io.without_dc(io.load_touchstone(_WPD)), []
    universal._fixed_fit(net, 11, notes=notes)
    assert notes == []
    monkeypatch.setattr(universal, "VectorFitting", Short)
    universal._fixed_fit(net, 11, notes=notes)
    assert len(notes) == 1 and "did not converge in 3 iterations" in notes[0]


def test_a_fit_that_converges_in_its_last_iteration_is_no_failure(monkeypatch):
    net, notes = io.without_dc(io.load_touchstone(_WPD)), []
    needed = len(universal._fixed_fit(net, 11).delta_max_history)

    class Exact(universal.VectorFitting):
        def __init__(self, network):
            super().__init__(network)
            self.max_iterations = needed
    monkeypatch.setattr(universal, "VectorFitting", Exact)
    vf = universal._fixed_fit(net, 11, notes=notes)
    assert len(vf.delta_max_history) == needed and notes == []


def test_a_fit_the_samples_do_not_determine_names_the_order(monkeypatch):
    def fail(self, *a, **k):
        raise np.linalg.LinAlgError("SVD did not converge")
    monkeypatch.setattr(universal.VectorFitting, "vector_fit", fail)
    res = engine.convert(ConverterState(max_order=40, fixed_order=True), io.load_touchstone(_WPD))
    assert not res.ok and "fixed model order 40" in res.error and "81 frequency points" in res.error


def test_a_design_keeps_the_fixed_order():
    assert ConverterState.from_json(ConverterState(fixed_order=True).to_json()).fixed_order is True
    assert ConverterState.from_json('{"max_order": 9}').fixed_order is False
    with pytest.raises(ValueError, match="fixed_order must be true or false"):
        ConverterState.from_json('{"fixed_order": "maybe"}')


def _cli(*args):
    return subprocess.run([sys.executable, "-m", "snp2le", "-b", "convert", *args], cwd=_ROOT,
                          capture_output=True, encoding="utf-8", errors="replace")


def test_the_cli_fits_at_the_fixed_order(tmp_path):
    run = _cli(_WPD, "--order", "11", "--fixed-order", "-o", str(tmp_path / "wpd.spice"))
    assert run.returncode == 0, run.stderr
    assert "order=11" in run.stdout and "fixed order: fitted at model order 11" in run.stdout + run.stderr
    assert "ignored" not in run.stdout + run.stderr


def test_the_cli_searches_by_default(tmp_path):
    run = _cli(_WPD, "--order", "11", "-o", str(tmp_path / "wpd.spice"))
    assert run.returncode == 0, run.stderr
    assert "order=7" in run.stdout and "fixed order" not in run.stdout + run.stderr


def test_the_cli_names_a_fixed_order_structure_mode_ignores(tmp_path):
    run = _cli(_WPD, "--mode", "structure", "--structure", "wilkinson-inphase", "--fixed-order",
               "-o", str(tmp_path / "wpd.spice"))
    assert run.returncode == 0, run.stderr
    assert "--fixed-order is ignored in structure mode" in run.stderr

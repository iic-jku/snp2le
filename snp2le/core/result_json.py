# SPDX-FileCopyrightText: 2026 Simon Dorrer
# SPDX-License-Identifier: Apache-2.0
"""result_json.py - a finished conversion as plain data, for other programs.

`result_dict(state, res)` describes what `engine.convert(state, net)` returned with dicts,
lists, strings, numbers, booleans and None only.  `--format json` writes it to a file, and a
program that calls the engine itself can take the dict.

The keys are a contract, documented in the README (Use from another program).  A key may be
added at any time.  Removing or renaming one, changing what it means, or a new value of
`mode`, `kind` or `noise` raises SCHEMA.
"""
from __future__ import annotations
import json
import math
import os

from .. import __version__
from .netlist import _silenced
from .state import RESULT_FORMAT

SCHEMA = 1
GROUND = "0"                                          # the IR's ground node


def _number(value):
    """A finite float, else None: JSON has no NaN or infinity."""
    if value is None:
        return None
    value = float(value)
    return value if math.isfinite(value) else None


def _element(e, ir):
    value = _number(e.value)
    if value is None:                                 # a null here would read as a missing value
        raise ValueError(f"element {e.name} has no finite value ({e.value})")
    return {
        "kind": e.kind,
        "name": e.name,
        "nodes": list(e.nodes),
        "ctrl": list(e.ctrl),
        "value": value,
        "label": e.label or e.name,
        "noisy": e.kind == "R" and not _silenced(e, ir),
    }


def _coupling(a, b, k):
    k = _number(k)
    if k is None:
        raise ValueError(f"the coupling of {a} and {b} has no finite value")
    return {"inductors": [a, b], "k": k}


def _noise(res):
    if res.physical:                                  # its resistors are real loss, if it has any
        noisy = any(e.kind == "R" and not _silenced(e, res.ir) for e in res.ir.elements)
        return "thermal" if noisy else "noiseless"    # as the GUI's noise row says
    if res.noise is None:
        return "noiseless"
    return "thermal" if res.noise.ok else "not added"


def result_dict(state, res) -> dict:
    """The conversion `res` of `state` as plain data.  `state` is the one the conversion ran
    with, since the source and the structure key are read from it.  Raises ValueError for a
    conversion that failed or whose circuit holds a value that is no finite number."""
    if not res.ok:
        raise ValueError(res.error or "the conversion failed")
    ir = res.ir
    universal = res.mode == "universal"
    return {
        "format": RESULT_FORMAT,
        "schema": SCHEMA,
        "version": __version__,
        "source": os.path.basename(state.source_path or "") or None,
        "mode": res.mode,
        "structure": None if universal else state.structure_key,
        "circuit": {
            "ports": list(ir.ports),
            "ground": GROUND,
            "physical": bool(ir.physical),
            "elements": [_element(e, ir) for e in ir.elements],
            "couplings": [_coupling(a, b, k) for a, b, k in ir.couplings],
        },
        "values": [{"label": label, "value": _number(value), "unit": unit,
                    "tolerance_percent": _number(res.value_drift.get(label))}
                   for label, value, unit in res.value_rows],
        # a figure that only the other mode has is None
        "fit": {
            "f_min": _number(res.freq[0]),
            "f_max": _number(res.freq[-1]),
            "f_extract": _number(res.metrics.get("f_extract")),
            "rms_error": _number(res.rms_error),
            "order": int(res.model_order) if universal else None,
            "poles": int(res.n_poles) if universal else None,
            "passive": bool(res.passive),
            "sigma_max": _number(res.sigma_max),
            "passivity_ceiling": _number(res.passivity_ceiling) if universal else None,
            "dc_solvable": None if res.dc is None else bool(res.dc.ok),
            "dc_pinned": None if res.dc_pin is None else bool(res.dc_pin.ok),
            "noise": _noise(res),
        },
        "notes": list(res.messages),
    }


def render(state, res) -> str:
    """`result_dict()` as JSON text."""
    return json.dumps(result_dict(state, res), indent=2, allow_nan=False) + "\n"

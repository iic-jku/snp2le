# SPDX-FileCopyrightText: 2026 Simon Dorrer
# SPDX-License-Identifier: Apache-2.0
"""test_result_json.py - the result as data for other programs (no Qt).

The keys and the structure models' element names are a contract with programs outside this
repo, so a test that fails here because one changed means SCHEMA has to go up, or the change
has to go.  Run with: pytest -q
"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest

from snp2le import __version__, cli
from snp2le.core import engine, io, netlist, result_json
from snp2le.core.ir import CircuitIR, Element
from snp2le.core.state import ConverterState

_EXAMPLES = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                         "snp2le", "examples")
_BPF = os.path.join(_EXAMPLES, "bpf_ihp-sg13g2.s2p")
_WPD = os.path.join(_EXAMPLES, "wpd_ihp-sg13g2.s3p")
_COIL = os.path.join(_EXAMPLES, "ind_d20_w7_sp3_nw1_r10_ihp-sg13g2.s2p")

# structure key -> (example, element names in order, coupled inductors)
_STRUCTURES = {
    "inductor-pi": (_COIL, "Ls Rs C1 R1 C2 R2", []),
    "mim-cap": (os.path.join(_EXAMPLES, "mim_cap_170fF_ihp-sg13g2.s2p"), "Cs Ls Rs C1 C2", []),
    "tline-rlgc": (os.path.join(_EXAMPLES, "tline_100um_ihp-sg13g2.s2p"),
                   "Ls1 Rs1 Csh1 Rsh1 Ls2 Rs2 Csh2 Rsh2", []),
    "wilkinson-inphase": (_WPD, "Cin_p2 L_p2 Cout_p2 Cin_p3 L_p3 Cout_p3 Riso", []),
    "wilkinson": (_WPD, "L1 C1t C1b Rint Lint C2a L2 C2b C3a L3 C3b", []),
    "balun": (os.path.join(_EXAMPLES, "balun_ihp-sg13cmos5l.s4p"),
              "Rp1 L5 L7 Rp2 Rs1 L8 L9 Rs2", [["L5", "L9"], ["L7", "L8"]]),
    "branchline": (os.path.join(_EXAMPLES, "blc_ihp-sg13g2.s4p"),
                   "L0 R0 L1 R1 L2 R2 L3 R3 C1 C2 C3 C4", []),
}


def _convert(path, **options):
    state = ConverterState(source_path=path, **options)
    res = engine.convert(state, io.load_touchstone(path))
    assert res.ok, res.error
    return state, res


def _strict(text):
    """json.loads that refuses NaN and Infinity, which are no JSON."""
    def refuse(name):
        raise AssertionError(f"{name} in the JSON")
    return json.loads(text, parse_constant=refuse)


def _rebuilt(data, name):
    """The circuit as a program outside snp2le has it, from the JSON and a name of its own."""
    circuit = data["circuit"]
    return CircuitIR(
        name=name, ports=circuit["ports"], physical=circuit["physical"],
        elements=[Element(e["kind"], e["name"], tuple(e["nodes"]), e["value"],
                          tuple(e["ctrl"]), e["label"],
                          e["noisy"] if e["kind"] == "R" else None)
                  for e in circuit["elements"]],
        couplings=[(*c["inductors"], c["k"]) for c in circuit["couplings"]])


def _body(text):
    """A netlist from its subcircuit line on, without the header comments."""
    lines = text.splitlines()
    start = next(i for i, line in enumerate(lines)
                 if line.lower().startswith((".subckt", "subckt")))
    return lines[start:]


_CASES = [(_BPF, dict(max_order=13)), (_WPD, dict(max_order=6, thermal_noise=True)),
          (_COIL, dict(max_order=6)),                                     # with a DC pin
          (_COIL, dict(mode="structure", structure_key="inductor-wideband", basic_model=True)),
          (_STRUCTURES["branchline"][0],                                  # a silenced resistor
           dict(mode="structure", structure_key="branchline", iso_resistor=False))]
_CASES += [(path, dict(mode="structure", structure_key=key))
           for key, (path, _, _) in _STRUCTURES.items()]


@pytest.mark.parametrize("path, options", _CASES, ids=lambda v: (
    os.path.basename(v)[:9] if isinstance(v, str) else v.get("structure_key", "universal")))
def test_the_json_alone_rebuilds_every_netlist(path, options):
    """Ports, control nodes, couplings, the resistors' noise and every digit of the values: a
    netlist of any dialect follows from the JSON, line by line."""
    state, res = _convert(path, **options)
    data = _strict(result_json.render(state, res))
    ir = _rebuilt(data, res.ir.name)
    assert data["circuit"]["ground"] == "0"
    for render, text in ((netlist.render_ngspice, res.ngspice),
                         (netlist.render_vacask, res.vacask), (netlist.render_xyce, res.xyce)):
        assert _body(render(ir)) == _body(text)
    assert data["circuit"]["physical"] is (data["mode"] == "structure")


def test_the_keys_are_the_documented_ones():
    state, res = _convert(_BPF, max_order=6)
    data = result_json.result_dict(state, res)
    assert list(data) == ["format", "schema", "version", "source", "mode", "structure",
                          "circuit", "values", "fit", "notes"]
    assert list(data["circuit"]) == ["ports", "ground", "physical", "elements", "couplings"]
    assert {tuple(e) for e in data["circuit"]["elements"]} == {
        ("kind", "name", "nodes", "ctrl", "value", "label", "noisy")}
    assert {tuple(v) for v in data["values"]} == {
        ("label", "value", "unit", "tolerance_percent")}
    assert list(data["fit"]) == [
        "f_min", "f_max", "f_extract", "rms_error", "order", "poles", "passive", "sigma_max",
        "passivity_ceiling", "dc_solvable", "dc_pinned", "noise"]
    assert (data["format"], data["schema"], data["version"]) == ("snp2le-result", 1, __version__)


@pytest.mark.parametrize("key", _STRUCTURES)
def test_a_structure_keeps_its_element_names(key):
    path, names, coupled = _STRUCTURES[key]
    data = result_json.result_dict(*_convert(path, mode="structure", structure_key=key))
    assert " ".join(e["name"] for e in data["circuit"]["elements"]) == names
    assert [c["inductors"] for c in data["circuit"]["couplings"]] == coupled
    if key == "inductor-pi":                                  # the label is not the name
        assert [e["label"] for e in data["circuit"]["elements"]][:2] == ["L_s", "R_s"]


@pytest.mark.parametrize("key, options, names", [
    ("tline-rlgc", dict(n_segments=1), "Ls1 Rs1 Csh1 Rsh1"),
    ("wilkinson-inphase", dict(iso_resistor=False), "Cin_p2 L_p2 Cout_p2 Cin_p3 L_p3 Cout_p3"),
    ("branchline", dict(iso_resistor=False), "L0 Rloop L1 L2 L3 C1 C2 C3 C4")])
def test_the_options_that_change_the_element_names(key, options, names):
    data = result_json.result_dict(*_convert(_STRUCTURES[key][0], mode="structure",
                                             structure_key=key, **options))
    assert " ".join(e["name"] for e in data["circuit"]["elements"]) == names


def test_universal_figures():
    # a band limit between two samples, so the band of the data differs from the setting
    state, res = _convert(_COIL, max_order=6, f_min=1.1e9, f_max=50.1e9)
    data = result_json.result_dict(state, res)
    fit = data["fit"]
    assert (data["mode"], data["structure"]) == ("universal", None)
    assert data["source"] == os.path.basename(_COIL)          # no folder of this machine
    assert (fit["f_min"], fit["f_max"]) == (res.freq[0], res.freq[-1])
    assert fit["f_min"] > 1.1e9 and fit["f_max"] < 50.1e9
    assert (fit["order"], fit["poles"]) == (res.model_order, res.n_poles)
    assert fit["rms_error"] == res.rms_error and fit["sigma_max"] == res.sigma_max
    assert fit["passive"] is res.passive and fit["passivity_ceiling"] == 1.0
    assert fit["dc_solvable"] is True and fit["dc_pinned"] is True
    assert fit["f_extract"] is None
    assert data["notes"] == res.messages != []
    assert all(e["label"] == e["name"] for e in data["circuit"]["elements"])
    assert _convert(_BPF, max_order=6)[1].dc_pin is None      # no 0 Hz sample in that file
    assert result_json.result_dict(*_convert(_BPF, max_order=6))["fit"]["dc_pinned"] is None


def test_structure_figures():
    """What only a universal fit has is null, sigma_max among them, which is NaN in Results."""
    state, res = _convert(_COIL, mode="structure", structure_key="inductor-pi",
                          f_extract=10.1e9)                   # between two samples
    data = result_json.result_dict(state, res)
    fit = data["fit"]
    assert (data["mode"], data["structure"]) == ("structure", "inductor-pi")
    assert {k for k, v in fit.items() if v is None} == {
        "order", "poles", "sigma_max", "passivity_ceiling", "dc_solvable", "dc_pinned"}
    assert fit["f_extract"] == res.metrics["f_extract"] != 10.1e9
    assert [(v["label"], v["value"], v["unit"]) for v in data["values"]] == res.value_rows
    assert {v["label"]: v["tolerance_percent"] for v in data["values"]
            if v["tolerance_percent"] is not None} == res.value_drift != {}
    data = result_json.result_dict(*_convert(_WPD, mode="structure", structure_key="wilkinson"))
    assert data["values"] and all(v["tolerance_percent"] is None for v in data["values"])
    res.value_rows[0] = ("Q", float("inf"), "")               # a lossless winding
    assert _strict(result_json.render(state, res))["values"][0]["value"] is None


def test_the_checks_are_those_of_the_result():
    """Each can fail, and a ceiling counts only where enforcement worked towards it."""
    state, res = _convert(_WPD, max_order=6, enforce_passivity=False, passivity_ceiling=1.05)
    fit = result_json.result_dict(state, res)["fit"]
    assert fit["passive"] is False and fit["sigma_max"] > fit["passivity_ceiling"] == 1.0
    state, res = _convert(_COIL, max_order=6)
    res.dc.ok = res.dc_pin.ok = False
    fit = result_json.result_dict(state, res)["fit"]
    assert fit["dc_solvable"] is False and fit["dc_pinned"] is False


def test_the_noise_state_and_the_noisy_resistors():
    def noise(path, **options):
        data = result_json.result_dict(*_convert(path, **options))
        noisy = [e["name"] for e in data["circuit"]["elements"] if e["noisy"]]
        return data["fit"]["noise"], noisy

    assert noise(_WPD, max_order=6) == ("noiseless", [])
    state, names = noise(_WPD, max_order=6, thermal_noise=True)
    assert state == "thermal" and names and all(n.startswith("Rnz_e") for n in names)
    assert noise(_WPD, max_order=6, thermal_noise=True, enforce_passivity=False) == (
        "not added", [])
    assert noise(_WPD, mode="structure", structure_key="wilkinson-inphase") == (
        "thermal", ["Riso"])
    # no resistor with noise is left, and the GUI's noise row calls that noiseless too
    for path, key in ((_WPD, "wilkinson-inphase"), (_STRUCTURES["branchline"][0], "branchline")):
        assert noise(path, mode="structure", structure_key=key, iso_resistor=False) == (
            "noiseless", [])


def test_a_failed_or_non_finite_conversion_has_no_result():
    state = ConverterState(mode="structure", structure_key="balun")
    res = engine.convert(state, io.load_touchstone(_BPF))
    assert not res.ok
    with pytest.raises(ValueError, match="4-port"):
        result_json.result_dict(state, res)
    state, res = _convert(_COIL, mode="structure")
    res.ir.elements[0].value = float("inf")
    with pytest.raises(ValueError, match="Ls has no finite value"):
        result_json.result_dict(state, res)
    state, res = _convert(_STRUCTURES["balun"][0], mode="structure", structure_key="balun")
    res.ir.couplings[0] = (*res.ir.couplings[0][:2], float("nan"))
    with pytest.raises(ValueError, match="coupling of L5 and L9 has no finite value"):
        result_json.result_dict(state, res)
    res.ok, res.error = False, ""
    with pytest.raises(ValueError, match="the conversion failed"):
        result_json.result_dict(state, res)


def test_the_writer_refuses_nan(monkeypatch):
    monkeypatch.setattr(result_json, "result_dict", lambda state, res: {"x": float("nan")})
    with pytest.raises(ValueError):
        result_json.render(None, None)


def test_a_state_without_a_source():
    state, res = _convert(_BPF, max_order=6)
    for path in ("", None):
        state.source_path = path
        assert result_json.result_dict(state, res)["source"] is None


def test_the_readme_example_prints_the_progress_of_the_fit(monkeypatch, capsys):
    """A fit mutes sys.stdout, so a plain print in the callback showed nothing of it."""
    with open(os.path.join(os.path.dirname(_EXAMPLES), "..", "README.md"), encoding="utf-8") as fh:
        section = fh.read().split("### Use from another program")[1]
    code = re.search(r"```python\n(.*?)```", section, re.S).group(1)
    reports = []
    convert = engine.convert

    def counted(state, net, progress):
        def report(fraction, message):
            reports.append(message)
            progress(fraction, message)
        return convert(state, net, progress=report)

    monkeypatch.setattr(engine, "convert", counted)
    names = {}
    exec(code.replace('"bpf.s2p"', repr(_BPF)), names)
    assert names["data"]["fit"]["order"] == 13
    assert len(capsys.readouterr().out.splitlines()) == len(reports) > 15


def test_cli_writes_the_result_and_no_netlist(tmp_path, capsys, monkeypatch):
    """Without -o the file is <source>_result.json, so a design saved as <source>.json stays."""
    monkeypatch.chdir(tmp_path)
    design = tmp_path / "bpf_ihp-sg13g2.json"
    design.write_text(ConverterState(max_order=9).to_json())
    assert cli.main(["convert", _BPF, "--order", "6", "--format", "json"]) == 0
    assert "(json, rms=" in capsys.readouterr().out
    assert sorted(os.listdir(tmp_path)) == ["bpf_ihp-sg13g2.json", "bpf_ihp-sg13g2_result.json"]
    assert ConverterState.from_json(design.read_text()).max_order == 9
    data = _strict((tmp_path / "bpf_ihp-sg13g2_result.json").read_text(encoding="ascii"))
    assert data["source"] == "bpf_ihp-sg13g2.s2p" and data["fit"]["order"] <= 6
    assert cli.main(["convert", _BPF, "--order", "6", "--format", "json", "-o",
                     str(tmp_path / "sub" / "my-model.json"), "--quiet"]) == 0
    assert _strict((tmp_path / "sub" / "my-model.json").read_text()) == data
    assert capsys.readouterr().err == ""                       # no .SUBCKT name to warn about


def test_cli_removes_a_stale_result_when_the_conversion_fails(tmp_path, capsys):
    out = tmp_path / "wpd.json"
    fails = ["convert", _WPD, "--order", "6", "--no-passive", "--thermal-noise",
             "--format", "json", "-o", str(out), "--quiet"]
    result = result_json.render(*_convert(_WPD, max_order=6))
    for stale in (result, result[:len(result) // 2]):         # whole, and cut short by a kill
        out.write_text(stale)
        assert cli.main(fails) == 1
        assert not out.exists() and "removed" in capsys.readouterr().err


def test_cli_keeps_a_saved_design_when_the_conversion_fails(tmp_path, capsys):
    """-o named the design by mistake.  Nothing was converted, so nothing takes its place."""
    design = tmp_path / "wpd.json"
    design.write_text(ConverterState(max_order=9).to_json())
    assert cli.main(["convert", _WPD, "--order", "6", "--no-passive", "--thermal-noise",
                     "--format", "json", "-o", str(design), "--quiet"]) == 1
    assert ConverterState.from_json(design.read_text()).max_order == 9
    err = capsys.readouterr().err
    assert "no conversion result" in err and "removed" not in err


@pytest.mark.parametrize("text, kept", [
    ("[1, 2]", True), ("1", True), ('{"format": "other"}', True),
    ("[" * 200000 + "]" * 200000, False)],                    # too deep for the parser
    ids=["list", "number", "other-format", "too-deep"])
def test_which_json_file_a_failed_conversion_leaves(tmp_path, capsys, text, kept):
    out = tmp_path / "wpd.json"
    out.write_text(text)
    assert cli.main(["convert", _WPD, "--order", "6", "--no-passive", "--thermal-noise",
                     "--format", "json", "-o", str(out), "--quiet"]) == 1
    assert out.exists() is kept and "[FAIL]" in capsys.readouterr().err
    assert cli._is_other_json(str(tmp_path / "missing.json")) is False


def test_cli_goes_on_after_a_circuit_without_a_result(tmp_path, capsys, monkeypatch):
    """A value that is no finite number fails its own file, not the batch."""
    monkeypatch.chdir(tmp_path)
    convert = engine.convert

    def broken(state, net, **kwargs):
        res = convert(state, net, **kwargs)
        if state.source_path == _WPD:
            res.ir.elements[0].value = float("nan")
        return res

    monkeypatch.setattr(engine, "convert", broken)
    (tmp_path / "wpd_ihp-sg13g2_result.json").write_text('{"format": "snp2le-result"}')
    assert cli.main(["convert", _WPD, _BPF, "--order", "6", "--format", "json"]) == 1
    err = capsys.readouterr().err
    assert f"[FAIL] {_WPD}" in err and "no finite value" in err
    assert os.listdir(tmp_path) == ["bpf_ihp-sg13g2_result.json"]


def test_a_result_is_refused_as_a_design():
    """It used to load as a design with nearly every setting at its default."""
    text = result_json.render(*_convert(_BPF, max_order=6))
    with pytest.raises(ValueError, match="conversion result"):
        ConverterState.from_json(text)
    assert ConverterState.from_json('{"format": "other", "max_order": 9}').max_order == 9

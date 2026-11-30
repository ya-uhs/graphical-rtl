"""Schema and validation of the connection YAML."""

from __future__ import annotations

from pathlib import Path

import pytest

from graphical_rtl.check import DesignError, resolve
from graphical_rtl.schema import Const, Design, PinRef, PortRef, parse_source
from graphical_rtl.svlib import SvLibrary
from graphical_rtl.yamlio import YamlError, load_design


def test_parse_source() -> None:
    assert parse_source("clk").ref == PortRef("clk")
    s = parse_source("~u_a.y")
    assert s.ref == PinRef("u_a", "y") and s.invert
    assert parse_source("8'hFF").ref == Const("8'hFF", 8)
    assert parse_source("'0").ref == Const("'0", None)
    assert parse_source("vid_pkg::MODE_A").ref == Const("vid_pkg::MODE_A", None)
    for bad in ("16", "'hFF", "~1'b0", "u-x", "a..b", "a.b.", "a[1", "a[]", "a[1:]", "a[(1]", "a[1;2]",
                "8'hFF[3:0]", "a [x] b"):
        with pytest.raises(ValueError):
            parse_source(bad)


def _errors(design: Design, lib: SvLibrary) -> str:
    with pytest.raises(DesignError) as ei:
        resolve(design, lib)
    return "\n".join(i.msg for i in ei.value.issues)


def test_valid(design: Design, lib: SvLibrary) -> None:
    res = resolve(design, lib)
    assert res.port_types["stats"].type == "vid_pkg::stats_t"
    assert res.port_types["cfg_offset"].type == "logic signed [8:0]"
    assert res.port_types["cfg_tpg_en"].type == "logic"  # logic and logic [0:0] pins


def test_unknown_things(design: Design, lib: SvLibrary) -> None:
    d = design.model_copy(deep=True)
    d.instances["u_mux"].params["DWX"] = 1
    d.nodes["u_mux"].connect["sel"] = "u_sel_reg.qq"
    d.nodes["u_tpg"].connect["enable"] = "cfg_nope"
    d.instances["u_tpg"].params["H_ACTIVE"] = "H_NOPE"
    msg = _errors(d, lib)
    assert "u_mux: module 'axis_mux2' has no parameter 'DWX'" in msg
    assert "u_mux.sel: 'lg_reg' has no port 'qq'" in msg
    assert "u_tpg.enable: no top-level port 'cfg_nope'" in msg
    assert "'H_NOPE' is not a top-level parameter" in msg


def test_unconnected(design: Design, lib: SvLibrary) -> None:
    d = design.model_copy(deep=True)
    del d.nodes["u_bright"].connect["offset"]
    del d.nodes["u_stats"].connect["m_axis_tready"]
    msg = _errors(d, lib)
    assert "u_bright.offset: input is not connected" in msg
    assert "input port 'cfg_offset' is not connected" in msg
    assert "input port 'm_axis_tready' is not connected" in msg


def test_unused_output(design: Design, lib: SvLibrary) -> None:
    d = design.model_copy(deep=True)
    del d.ports["stats"]
    assert "u_stats.stats: output is not connected" in _errors(d, lib)
    d.instances["u_stats"].unused.append("stats")
    resolve(d, lib)


def test_widths(design: Design, lib: SvLibrary) -> None:
    d = design.model_copy(deep=True)
    d.nodes["u_tpg"].connect["pattern_sel"] = "3'd1"
    d.nodes["u_mux"].connect["s0_axis_tdata"] = "u_tpg.m_axis_tvalid"
    msg = _errors(d, lib)
    assert "u_tpg.pattern_sel: width mismatch: constant 3'd1 is 3 bits" in msg
    assert "u_mux.s0_axis_tdata: width mismatch" in msg


def test_explicit_port_type(design: Design, lib: SvLibrary) -> None:
    d = design.model_copy(deep=True)
    d.ports["cfg_offset"].type = "logic [7:0]"
    assert "u_bright.offset: width mismatch" in _errors(d, lib)
    d.ports["cfg_offset"].type = "logic signed [8:0]"
    resolve(d, lib)


def test_width_from_top_parameter(design: Design, lib: SvLibrary) -> None:
    """(more in test_param_widths.py)"""
    d = design.model_copy(deep=True)
    d.instances["u_mux"].params["DW"] = "H_ACTIVE"
    assert "u_mux.s1_axis_tdata: width mismatch: u_tpg.m_axis_tdata -> u_mux.s1_axis_tdata (24 vs 16 bits)" in _errors(d, lib)
    d.parameters["H_ACTIVE"] = 24  # it happens to fit
    assert "(24 vs 25 bits when H_ACTIVE = 25)" in _errors(d, lib)


def test_name_clash(design: Design, lib: SvLibrary) -> None:
    d = design.model_copy(deep=True)
    d.nodes["clk"] = d.nodes.pop("u_sel_and")
    assert "'clk' is used both as port and node" in _errors(d, lib)


def test_duplicate_yaml_key(tmp_path: Path) -> None:
    f = tmp_path / "x.yaml"
    f.write_text("top: x\nfilelist: a.f\nnodes:\n  u_a: {kind: block, module: m}\n  u_a: {kind: block, module: m}\n")
    with pytest.raises(YamlError, match="u_a"):
        load_design(f)


def test_unknown_field_rejected(tmp_path: Path) -> None:
    f = tmp_path / "x.yaml"
    f.write_text("top: x\nfilelist: a.f\nnodes:\n  u_a: {kind: block, module: m, conect: {}}\n")
    with pytest.raises(YamlError, match="conect"):
        load_design(f)

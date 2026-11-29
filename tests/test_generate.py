"""YAML -> SV: the generated top is equivalent to the hand-written golden top."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest
from pyslang import ast, syntax

from graphical_rtl.check import Resolved, resolve
from graphical_rtl.export import export_drawio
from graphical_rtl.generate import generate_sv
from graphical_rtl.importer import import_drawio
from graphical_rtl.schema import Layout, SvStyle
from graphical_rtl.svlib import (
    Filelist,
    SvLibrary,
    members,
    parameters,
    port_connections,
    port_list,
    top_instances,
)

from .conftest import VPIPE

Netlist = tuple[dict[str, tuple[str, tuple[tuple[str, str], ...]]], set[frozenset[str]]]


def _symbol_name(e: ast.Expression) -> str:
    while True:
        if isinstance(e, ast.AssignmentExpression):
            e = e.left
        elif isinstance(e, ast.ConversionExpression):
            e = e.operand
        elif isinstance(e, ast.NamedValueExpression):
            return e.symbol.name
        else:
            raise AssertionError(f"unexpected connection expression {e.kind}")


def netlist(sv: Path, top: str) -> Netlist:
    """Instances (module, parameter values) and nets as sets of endpoints."""
    comp = ast.Compilation()
    for f in Filelist.read(VPIPE / "vpipe.f").files:
        comp.addSyntaxTree(syntax.SyntaxTree.fromFile(str(f)))
    comp.addSyntaxTree(syntax.SyntaxTree.fromFile(str(sv)))
    inst = next(t for t in top_instances(comp) if t.name == top)
    top_ports = {p.name for p in port_list(inst)}
    instances: dict[str, tuple[str, tuple[tuple[str, str], ...]]] = {}
    nets: dict[str, set[str]] = {}
    for m in members(inst):
        if not isinstance(m, ast.InstanceSymbol):
            continue
        params = tuple(
            (p.name, str(p.value))
            for p in parameters(m)
            if isinstance(p, ast.ParameterSymbol) and not p.isLocalParam
        )
        instances[m.name] = (m.definition.name, params)
        for c in port_connections(m):
            nets.setdefault(_symbol_name(c.expression), set()).add(f"{m.name}.{c.port.name}")
    for name, ends in nets.items():
        if name in top_ports:
            ends.add(f"top:{name}")
    return instances, {frozenset(v) for v in nets.values()}


@pytest.fixture()
def generated(resolved: Resolved, tmp_path: Path) -> Path:
    out = tmp_path / "vpipe_top.sv"
    out.write_text(generate_sv(resolved))
    return out


def test_equivalent_to_golden(generated: Path) -> None:
    golden = netlist(VPIPE / "rtl" / "golden" / "vpipe_top.sv", "vpipe_top")
    gen = netlist(generated, "vpipe_top")
    assert gen[0] == golden[0]  # same instances, modules and parameter values
    assert gen[1] == golden[1]  # same connectivity


def test_same_ports_as_golden(generated: Path) -> None:
    def ports(sv: Path) -> list[tuple[str, str, str]]:
        comp = ast.Compilation()
        for f in Filelist.read(VPIPE / "vpipe.f").files:
            comp.addSyntaxTree(syntax.SyntaxTree.fromFile(str(f)))
        comp.addSyntaxTree(syntax.SyntaxTree.fromFile(str(sv)))
        top = next(t for t in top_instances(comp) if t.name == "vpipe_top")
        return [(p.name, str(p.direction), str(p.type))
                for p in port_list(top) if isinstance(p, ast.PortSymbol)]

    assert ports(generated) == ports(VPIPE / "rtl" / "golden" / "vpipe_top.sv")


def test_plain_sv(generated: Path, lib: SvLibrary) -> None:
    sv = generated.read_text()
    assert lib.check_top(sv, str(generated), "vpipe_top") == []
    assert "interface" not in sv and "assign" not in sv
    assert "vid_pkg::stats_t" in sv  # original type name, not a copy
    assert "logic signed [8:0]" in sv
    for line in sv.splitlines():
        code = line.split("//")[0]
        assert not re.search(r"\(\s*u_\w+\.", code), f"hierarchical reference: {line}"


verilator = pytest.mark.skipif(shutil.which("verilator") is None, reason="verilator not installed")


@verilator
def test_verilator_lint_clean(generated: Path) -> None:
    r = subprocess.run(["make", "-C", str(VPIPE), "lint", f"TOP_SV={generated}"],
                       capture_output=True, text=True, timeout=300)
    out = r.stdout + r.stderr
    assert r.returncode == 0, out
    assert "%Warning" not in out and "%Error" not in out, out


@verilator
def test_testbench_passes(generated: Path, tmp_path: Path) -> None:
    r = subprocess.run(["make", "-C", str(VPIPE), "sim", f"TOP_SV={generated}", "NAME=pytest"],
                       capture_output=True, text=True, timeout=600)
    out = r.stdout + r.stderr
    shutil.rmtree(VPIPE / "build" / "pytest", ignore_errors=True)
    assert r.returncode == 0, out
    assert re.search(r"^PASS$", out, re.M), out


def test_assign_only_where_needed(resolved: Resolved, lib: SvLibrary, tmp_path: Path) -> None:
    """Outputs fed by a constant, an inversion or an input port need an assign."""
    d = resolved.design.model_copy(deep=True)
    d.ports["dbg_const"] = d.ports["s_axis_tready"].model_copy(update={"from_": "1'b1", "type": "logic"})
    d.ports["dbg_inv"] = d.ports["s_axis_tready"].model_copy(update={"from_": "~u_sel_reg.q", "type": None})
    d.ports["dbg_thru"] = d.ports["s_axis_tready"].model_copy(update={"from_": "cfg_use_tpg", "type": "logic"})
    d.nodes["u_sel_and"].connect["b"] = "~cfg_tpg_en"
    sv = generate_sv(resolve(d, lib))
    out = tmp_path / "vpipe_top.sv"
    out.write_text(sv)
    assert lib.check_top(sv, str(out), "vpipe_top") == []
    assert "assign dbg_const = 1'b1;" in sv
    assert "~u_sel_reg__q" in sv
    assert ".b (~cfg_tpg_en)" in sv
    assert re.search(r"assign dbg_thru\s+= cfg_use_tpg;", sv)


def test_sv_style(resolved: Resolved, lib: SvLibrary, tmp_path: Path) -> None:
    """Formatting options change the text, never the meaning."""
    d = resolved.design.model_copy(deep=True)
    d.sv = SvStyle(net_name="w_{inst}_{port}", indent=4, align=False, params="multiline",
                   default_nettype_none=True, header=["Copyright (c) Example", "Top: {top}"])
    sv = generate_sv(resolve(d, lib), "vpipe_top.yaml")
    out = tmp_path / "vpipe_top.sv"
    out.write_text(sv)
    assert sv.startswith("// Copyright (c) Example\n// Top: vpipe_top\n")
    assert "`default_nettype none" in sv and sv.rstrip().endswith("`default_nettype wire")
    assert "    logic [23:0] w_u_tpg_m_axis_tdata;" in sv
    assert "    tpg #(\n        .H_ACTIVE (H_ACTIVE),\n" not in sv  # align: false
    assert "    tpg #(\n        .H_ACTIVE(H_ACTIVE),\n        .V_ACTIVE(V_ACTIVE)\n    ) u_tpg (" in sv
    assert lib.check_top(sv, str(out), "vpipe_top") == []
    assert netlist(out, "vpipe_top") == netlist(VPIPE / "rtl" / "golden" / "vpipe_top.sv", "vpipe_top")
    if shutil.which("verilator"):
        r = subprocess.run(["make", "-C", str(VPIPE), "lint", f"TOP_SV={out}"],
                           capture_output=True, text=True, timeout=300)
        assert r.returncode == 0 and "%Warning" not in r.stdout + r.stderr, r.stdout + r.stderr


def test_sv_style_checks() -> None:
    for bad in ("{inst}_net", "1{inst}{port}", "{inst}{port}{x}"):
        with pytest.raises(ValueError):
            SvStyle(net_name=bad)


def test_sv_style_kept_through_drawio(resolved: Resolved, lib: SvLibrary) -> None:
    d = resolved.design.model_copy(deep=True)
    d.sv = SvStyle(indent=3, params="multiline", header=["line 1", "line 2"])
    text, _ = export_drawio(resolve(d, lib), Layout())
    assert import_drawio(text, VPIPE, lib).design.sv == d.sv

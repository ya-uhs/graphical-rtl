"""SV interface ports: one pin and one wire, an interface instance in the top."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

from graphical_rtl.check import DesignError, resolve
from graphical_rtl.generate import generate_sv
from graphical_rtl.schema import Design
from graphical_rtl.svlib import SvLibrary
from graphical_rtl.sync import Paths, generate, sync
from graphical_rtl.yamlio import load_design, load_design_text

ROOT = Path(__file__).resolve().parents[1]
VPIPE_IF = ROOT / "examples" / "vpipe_if"
CORE_YAML = VPIPE_IF / "vpipe_core.yaml"


@pytest.fixture(scope="module")
def iflib() -> SvLibrary:
    return SvLibrary.from_filelist(VPIPE_IF / "vpipe_if.f")


def test_interface_ports_are_read(iflib: SvLibrary) -> None:
    assert "axis_if" in iflib.interfaces
    assert "axis_if" not in iflib.modules  # an interface is not a block
    m = iflib.modules["axis_reg_if"]
    s, out = m.port("s_axis"), m.port("m_axis")
    assert s is not None and out is not None
    assert (s.direction, s.type) == ("input", "axis_if.slave")
    assert (out.direction, out.type) == ("output", "axis_if.master")
    assert s.iface is not None and ("tready", "output") in s.iface.members


def test_generated_core(iflib: SvLibrary) -> None:
    res = resolve(load_design(CORE_YAML), iflib)
    sv = generate_sv(res, "vpipe_core.yaml")
    assert iflib.check_top(sv, "vpipe_core.sv", "vpipe_core") == []
    # interface ports in the header (no direction), one interface instance per driver
    assert re.search(r"^\s+axis_if\.slave\s+s_axis,$", sv, re.M)
    assert re.search(r"^\s+axis_if\.master\s+m_axis,$", sv, re.M)
    assert re.search(r"^\s+axis_if #\(\.DW\(24\)\) u_mux__m_axis \(\);$", sv, re.M)
    assert re.search(r"\.s_axis\s+\(u_mux__m_axis\)", sv)
    assert re.search(r"\.m_axis\s+\(m_axis\)", sv)  # straight to the top port
    for line in sv.splitlines():
        code = line.split("//")[0]
        assert not re.search(r"\(\s*u_\w+\.", code), f"hierarchical reference: {line}"


def _design(text: str) -> Design:
    return load_design_text(text, "t.yaml")


HEAD = """
top: t
filelist: x.f
ports:
  clk: {dir: input}
  rst_n: {dir: input}
"""


def _errors(text: str, lib: SvLibrary) -> str:
    with pytest.raises(DesignError) as ei:
        resolve(_design(text), lib)
    return "\n".join(i.msg for i in ei.value.issues)


def test_fan_out_to_two_slaves_is_refused(iflib: SvLibrary) -> None:
    msg = _errors(HEAD + """
  s_axis: {dir: input}
  a_axis: {dir: output, from: u_a.m_axis}
  b_axis: {dir: output, from: u_b.m_axis}
nodes:
  u_a: {kind: block, module: axis_reg_if, connect: {clk: clk, rst_n: rst_n, s_axis: s_axis}}
  u_b: {kind: block, module: axis_reg_if, connect: {clk: clk, rst_n: rst_n, s_axis: s_axis}}
""", iflib)
    assert "axis_if.tready is driven by" in msg


def test_interface_to_signal_is_refused(iflib: SvLibrary) -> None:
    msg = _errors(HEAD + """
  s_axis: {dir: input}
  m_axis: {dir: output, from: u_a.m_axis}
  x: {dir: output, from: u_b.m_axis_tdata}
nodes:
  u_a: {kind: block, module: axis_reg_if, connect: {clk: clk, rst_n: rst_n, s_axis: s_axis}}
  u_b:
    kind: block
    module: axis_reg
    params: {DW: 24}
    unused: [m_axis_tvalid, m_axis_tuser, m_axis_tlast, s_axis_tready]
    connect: {clk: clk, rst_n: rst_n, s_axis_tdata: u_a.m_axis, s_axis_tvalid: "1'b0",
              s_axis_tuser: "1'b0", s_axis_tlast: "1'b0", m_axis_tready: "1'b1"}
""", iflib)
    assert "cannot connect the interface axis_if.master to the signal" in msg


def test_constant_and_inversion_are_refused(iflib: SvLibrary) -> None:
    msg = _errors(HEAD + """
  s_axis: {dir: input}
  m_axis: {dir: output, from: u_b.m_axis}
nodes:
  u_a: {kind: block, module: axis_reg_if, unused: [m_axis],
        connect: {clk: clk, rst_n: rst_n, s_axis: "'0"}}
  u_b: {kind: block, module: axis_reg_if, connect: {clk: clk, rst_n: rst_n, s_axis: "~s_axis"}}
""", iflib)
    assert "a constant cannot drive the interface" in msg
    assert "an interface cannot be inverted" in msg


def test_parameter_mismatch_is_refused(iflib: SvLibrary) -> None:
    msg = _errors(HEAD + """
  s_axis: {dir: input}
  m_axis: {dir: output, from: u_b.m_axis}
nodes:
  u_a: {kind: block, module: axis_reg_if, params: {DW: 16}, connect: {clk: clk, rst_n: rst_n, s_axis: s_axis}}
  u_b: {kind: block, module: axis_reg_if, connect: {clk: clk, rst_n: rst_n, s_axis: u_a.m_axis}}
""", iflib)
    assert "axis_if has DW=16 (from u_a.m_axis) but u_b has DW=24" in msg


def test_passthrough_is_refused(iflib: SvLibrary) -> None:
    msg = _errors(HEAD + """
  s_axis: {dir: input}
  m_axis: {dir: output, from: s_axis}
nodes:
  u_a: {kind: block, module: axis_reg_if, unused: [m_axis], connect: {clk: clk, rst_n: rst_n, s_axis: s_axis}}
""", iflib)
    # refused either way: the output port cannot get a type from another port
    assert "m_axis" in msg and ("passed straight" in msg or "cannot infer its type" in msg)


def test_round_trip_through_drawio(tmp_path: Path) -> None:
    """YAML -> draw.io -> YAML keeps the interface design."""
    dst = tmp_path / "vpipe_if"
    shutil.copytree(VPIPE_IF, dst, ignore=shutil.ignore_patterns(
        "build", "*.drawio", "*.layout.yaml", ".*.sync.json"))
    shutil.copytree(ROOT / "examples" / "vpipe" / "rtl", tmp_path / "vpipe" / "rtl")
    p = Paths.for_design(dst / "vpipe_core.yaml")
    before = load_design(p.yaml)
    log: list[str] = []
    sync(p, log.append)  # export
    assert p.drawio.exists()
    p.yaml.unlink()  # forget the YAML: rebuild it from the diagram
    from graphical_rtl.sync import do_import
    do_import(p, log.append)
    assert load_design(p.yaml) == before


def test_filelist_next_to_generated_sv(tmp_path: Path) -> None:
    out_dir = tmp_path / "gen"
    sv = generate(Paths.for_design(CORE_YAML), out_dir, lambda _m: None)
    fl = out_dir / "vpipe_core.f"
    lines = [x for x in fl.read_text().splitlines() if not x.startswith("//")]
    assert lines[-1] == "vpipe_core.sv"
    assert all(not Path(x).is_absolute() for x in lines)
    for x in lines:
        assert (out_dir / x).resolve().is_file(), x
    assert sv == out_dir / "vpipe_core.sv"


verilator = pytest.mark.skipif(shutil.which("verilator") is None, reason="verilator not installed")


@verilator
def test_core_lint_and_testbench(tmp_path: Path) -> None:
    out_dir = tmp_path / "gen"
    sv = generate(Paths.for_design(CORE_YAML), out_dir, lambda _m: None)
    # the generated file list alone is enough to compile the core
    r = subprocess.run(["verilator", "--lint-only", "-Wall", "-Wno-DECLFILENAME",
                        "-Wno-UNUSEDSIGNAL", "--top-module", "vpipe_core", "-f", "vpipe_core.f"],
                       cwd=out_dir, capture_output=True, text=True, timeout=300)
    assert r.returncode == 0 and "%Warning" not in r.stderr, r.stderr
    r = subprocess.run(["make", "-C", str(VPIPE_IF), "sim", f"TOP_SV={sv}",
                        f"BUILD={tmp_path / 'build'}"],
                       capture_output=True, text=True, timeout=600)
    out = r.stdout + r.stderr
    assert r.returncode == 0, out
    assert re.search(r"^PASS$", out, re.M), out

"""Stubs: blocks that are drawn before their module is written."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from graphical_rtl.check import DesignError
from graphical_rtl.cli import main
from graphical_rtl.drawio import Cell, page_model, read_cells, read_pages
from graphical_rtl.stubs import parse_pin, pin_text
from graphical_rtl.sync import Paths, run_check, run_generate, sync
from graphical_rtl.yamlio import load_design_text


def _quiet(_m: str) -> None:
    pass


YAML = """top: t
# the filter is yet to be written
ports:
  clk: {dir: input}
  x: {dir: input}
  y: {dir: output, from: u_f.dout}
nodes:
  u_f:
    kind: stub
    module: my_filter
    ports:
      clk: input
      din: input [7:0]   # samples
      dout: output logic [15:0]
    connect: {clk: clk, din: x}
"""


@pytest.fixture()
def p(tmp_path: Path) -> Paths:
    paths = Paths.for_design(tmp_path / "t.yaml")
    paths.yaml.write_text(YAML)
    run_generate(paths.yaml, tmp_path / "gen", _quiet)
    return paths


def _generate(p: Paths) -> list[str]:
    log: list[str] = []
    run_generate(p.yaml, p.base / "gen", log.append)
    return log


def _cells(p: Paths) -> dict[str, Cell]:
    return {c.id: c for c in read_cells(page_model(read_pages(p.drawio.read_text())[0]))}


def _gen(p: Paths, name: str) -> str:
    return (p.base / "gen" / name).read_text()


def _replace(path: Path, old: str, new: str) -> None:
    assert old in path.read_text(encoding="utf-8"), old
    path.write_text(path.read_text(encoding="utf-8").replace(old, new), encoding="utf-8")


@pytest.mark.parametrize("pin,direction,name,decl,back", [
    ("din", "input", "din", "input logic", "din"),
    ("din[7:0]", "input", "din", "input logic [7:0]", "din[7:0]"),
    (" dout [W-1:0] ", "output", "dout", "output logic [W-1:0]", "dout[W-1:0]"),
    ("m[3:0][7:0]", "output", "m", "output logic [3:0][7:0]", "m[3:0][7:0]"),
    ("px : vid_pkg::rgb_t", "input", "px", "input vid_pkg::rgb_t", "px : vid_pkg::rgb_t"),
    ("s: signed [8:0]", "input", "s", "input logic signed [8:0]", "s : logic signed [8:0]"),
    ("b : axis_if.slave", "input", "b", "axis_if.slave", "b : axis_if.slave"),
])
def test_what_is_written_on_a_pin(pin: str, direction: str, name: str, decl: str, back: str) -> None:
    assert parse_pin(pin, direction) == (name, decl)
    assert pin_text(name, decl) == back and parse_pin(back, direction) == (name, decl)


@pytest.mark.parametrize("pin", ["", "7:0", "a b", "module", "din[7:0", "din : ", "a; b"])
def test_what_is_not_a_port(pin: str) -> None:
    with pytest.raises(ValueError):
        parse_pin(pin, "input")


def test_generate(p: Paths) -> None:
    sv = re.sub(r" +", " ", _gen(p, "t.sv"))
    assert "my_filter u_f (\n .clk (clk),\n .din (x),\n .dout (y)\n );" in sv
    assert "input logic [7:0] x" in sv and "output logic [15:0] y" in sv
    assert _gen(p, "t.f").splitlines()[1:] == ["grtl_stubs/my_filter.sv", "t.sv"]
    stub = _gen(p, "grtl_stubs/my_filter.sv")
    assert "  input  logic [7:0]  din,\n" in stub and "  assign dout = '0;\n" in stub and "TODO" in stub
    assert "warning: u_f: 'my_filter' is a stub" in _generate(p)  # every time
    run_check(p.yaml, p.base / "gen", _quiet)


def test_diagram_and_back(p: Paths) -> None:
    c = _cells(p)
    block = c["node:u_f"]
    assert block.grtl == "stub" and block.style["dashed"] == "1" and "(stub)" in block.label
    pin = c["pin:u_f.din"]
    assert pin.attrs["port"] == "din[7:0]" and pin.elem.get("placeholder") == "port"
    assert pin.style["editable"] == pin.style["movable"] == pin.style["deletable"] == "1"
    before = load_design_text(p.yaml.read_text(), "t")
    assert main(["import", str(p.drawio)]) == 0
    assert load_design_text(p.yaml.read_text(), "t") == before
    assert "# the filter is yet to be written" in p.yaml.read_text() and "# samples" in p.yaml.read_text()
    y = p.yaml.read_text()
    assert main(["export", str(p.yaml)]) == 0 and main(["import", str(p.drawio)]) == 0
    assert p.yaml.read_text() == y and sync(p, _quiet) == "none"


# -- only what is marked is a stub -------------------------------------------------------


def test_unknown_module_is_still_an_error(p: Paths) -> None:
    _replace(p.yaml, "kind: stub", "kind: block")
    _replace(p.yaml, "    ports:\n      clk: input\n      din: input [7:0]   # samples\n"
             "      dout: output logic [15:0]\n", "")
    with pytest.raises(DesignError, match="module 'my_filter' is not in the file list"):
        _generate(p)


def test_every_instance_has_to_be_marked(p: Paths) -> None:
    _replace(p.yaml, "nodes:\n", "nodes:\n  u_g:\n    kind: block\n    module: my_filter\n"
             "    connect: {clk: clk, din: x}\n    unused: [dout]\n")
    with pytest.raises(DesignError, match="u_g: 'my_filter' is only a stub: mark this one as a stub"):
        _generate(p)


SECOND = """  u_g:
    kind: stub
    module: my_filter
    ports: {clk: input logic, dout: "output logic [15:0]", din: "input logic [7:0]"}
    connect: {clk: clk, din: x}
    unused: [dout]
"""


def test_two_instances_that_differ(p: Paths) -> None:
    p.yaml.write_text(p.yaml.read_text() + SECOND.replace("[7:0]", "[3:0]"))
    with pytest.raises(DesignError, match="u_g: the ports of the stub 'my_filter' differ from those of u_f: din"):
        _generate(p)


def test_parameters(p: Paths) -> None:
    _replace(p.yaml, "    module: my_filter\n", "    module: my_filter\n    params: {W: 12}\n")
    _replace(p.yaml, "din: input [7:0]", "din: input [W-1:0]")
    _generate(p)
    assert "my_filter #(.W(12)) u_f (" in _gen(p, "t.sv") and "input  logic [11:0] x" in _gen(p, "t.sv")
    assert "  parameter int W = 12\n" in _gen(p, "grtl_stubs/my_filter.sv")
    y = p.yaml.read_text()
    assert main(["import", str(p.drawio)]) == 0
    assert "W: 12" in p.yaml.read_text() and "din: input logic [W-1:0]" in p.yaml.read_text() and y
    assert sync(p, _quiet) == "none"


# -- the module gets written -------------------------------------------------------------


REAL = """module my_filter (
  input  logic        clk,
  input  logic [7:0]  din,
  output logic [15:0] dout
);
  always_ff @(posedge clk) dout <= {8'd0, din};
endmodule
"""


def _write_module(p: Paths, text: str = REAL) -> None:
    (p.base / "my_filter.sv").write_text(text)
    (p.base / "t.f").write_text("my_filter.sv\n")
    _replace(p.yaml, "top: t\n", "top: t\nfilelist: t.f\n")


def test_the_real_module_wins(p: Paths) -> None:
    _write_module(p)
    log = _generate(p)
    assert "warning: u_f: 'my_filter' is written by now (it is in the file list): make it kind: block" in log
    assert _gen(p, "t.f").splitlines()[1:] == ["../my_filter.sv", "t.sv"]
    _replace(p.yaml, "kind: stub", "kind: block")
    text = p.yaml.read_text()
    p.yaml.write_text(re.sub(r"    ports:\n(      .*\n)+", "", text))
    assert not [m for m in _generate(p) if m.startswith("warning")]
    assert _cells(p)["node:u_f"].grtl == "block"


@pytest.mark.parametrize("old,new,expect", [
    ("din,", "data,", "no port din, new port data"),
    ("[7:0]  din", "[9:0]  din", r"din is logic \[9:0\]"),
    ("input  logic        clk", "output logic        clk", "clk is an output"),
])
def test_real_module_with_other_ports(p: Paths, old: str, new: str, expect: str) -> None:
    _write_module(p, REAL.replace(old, new))
    with pytest.raises(DesignError, match=f"and not as the stub says: {expect}"):
        _generate(p)

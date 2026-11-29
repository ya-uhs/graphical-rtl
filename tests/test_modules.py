"""grtl modules: what there is to build with."""

from __future__ import annotations

from pathlib import Path

import pytest

from graphical_rtl.cli import main
from graphical_rtl.modules import BUILTIN_HEADER, list_modules
from graphical_rtl.svlib import SvLibrary

SV = """// Some Company. All rights reserved.

/* m: does a thing
 * in two lines */
module m #(parameter int W = 8, parameter type T = logic [3:0], localparam int D = W*2) (
  input logic [W-1:0] a, b, input [3:0] c, input wire d, input logic signed [D-1:0] e,
  input logic [W-1:0] u [0:3], input pk::s_t s, output T t);
endmodule

// not about n

module n (a, y); parameter W = 4; input [W-1:0] a; output [W-1:0] y; endmodule
// z: a pad
module z (input logic clk, inout wire pad); endmodule
module g (nowhere_if p); endmodule
interface bus_if; logic x; modport src (output x); endinterface
module h (bus_if p); endmodule
package pk; typedef struct packed {logic [7:0] r;} s_t; endpackage
"""


@pytest.fixture()
def lib2(tmp_path: Path) -> SvLibrary:
    (tmp_path / "a.sv").write_text(SV)
    (tmp_path / "a.f").write_text("a.sv\n")
    return SvLibrary.from_filelist(tmp_path / "a.f")


def test_a_module_with_its_comment_parameters_and_ports(lib2: SvLibrary) -> None:
    assert list_modules(lib2, ["m"]) == [
        "m #(W = 8, type T = logic[3:0])",
        "  // m: does a thing",
        "  // in two lines",
        "  input  a  logic [W-1:0]  (8 bits)",
        "  input  b  logic [W-1:0]  (8 bits)",
        "  input  c  logic [3:0]  (4 bits)",
        "  input  d  logic",
        "  input  e  logic signed [D-1:0]  (16 bits)",
        "  input  u  logic [W-1:0] [0:3]  (32 bits)",
        "  input  s  pk::s_t  (8 bits)",
        "  output t  T  (4 bits)",
    ]


def test_a_comment_belongs_to_the_module_right_below_it(lib2: SvLibrary) -> None:
    assert lib2.modules["n"].doc == ()
    assert lib2.modules["z"].doc == ("z: a pad",)


def test_old_style_ports_show_the_parameter(lib2: SvLibrary) -> None:
    assert list_modules(lib2, ["n"])[1:] == ["  input  a  logic [W-1:0]  (4 bits)",
                                             "  output y  logic [W-1:0]  (4 bits)"]


def test_what_cannot_be_used_says_why(lib2: SvLibrary) -> None:
    out = "\n".join(list_modules(lib2))
    assert "z  -- cannot be used: port 'pad' is an inout (not supported)" in out
    assert "g  -- cannot be used: the type of port 'p' is not known" in out
    assert "h  -- cannot be used: port 'p': interface ports must name a modport (e.g. bus_if.slave)" in out


def test_one_bit_is_a_bit(lib: SvLibrary) -> None:
    assert "  input  a  logic [W-1:0]  (1 bit)" in list_modules(lib, ["lg_and2"])


def test_all_of_them_own_modules_first(lib: SvLibrary) -> None:
    out = list_modules(lib)
    at = out.index(BUILTIN_HEADER)
    assert "axis_mux2 #(DW = 24)" in out[:at]
    assert "  //   sel = 0 -> s0, sel = 1 -> s1. Change sel only between frames." in out[:at]
    assert not [x for x in out[:at] if x.startswith("grtl_")]
    parts = out[at + 1:]
    assert len(parts) == len(lib.builtin)
    assert any(x.split() == "grtl_mux2 d0, d1, sel -> y // 2:1 multiplexer (sel = 1 selects d1)".split() for x in parts)


def test_interface_ports(capsys: pytest.CaptureFixture[str]) -> None:
    here = Path(__file__).resolve().parents[1] / "examples" / "vpipe_if"
    assert main(["modules", str(here / "vpipe_core.yaml"), "axis_mux2_if"]) == 0
    assert "  input  s0_axis  axis_if.slave  (interface)\n" in capsys.readouterr().out


def test_from_a_file_list_without_a_design(workdir: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["modules", str(workdir / "vpipe.f"), "axis_reg", "grtl_dff"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("axis_reg #(DW = 24)\n") and "\n\ngrtl_dff #(W = 1)  -- built in\n" in out


def test_an_unfinished_design_is_fine(workdir: Path, capsys: pytest.CaptureFixture[str]) -> None:
    y = workdir / "vpipe_top.yaml"
    y.write_text("top: vpipe_top\nfilelist: vpipe.f\nnodes:\n  u_x: {kind: block, module: nothing_like_it}\n"
                 "  u_s: {kind: stub, module: later, ports: {a: 'input [7:0]'}}\n")
    assert main(["modules", str(y)]) == 0
    out = capsys.readouterr().out
    assert "axis_reg #(DW = 24)" in out
    assert "later  -- stub: not written yet\n  input  a  logic [7:0]  (8 bits)\n" in out


def test_from_the_diagram_alone(workdir: Path, capsys: pytest.CaptureFixture[str]) -> None:
    y = workdir / "vpipe_top.yaml"
    assert main(["generate", str(y), "-o", str(workdir / "gen")]) == 0
    y.unlink()
    capsys.readouterr()
    assert main(["modules", str(workdir / "vpipe_top.drawio"), "tpg"]) == 0
    assert capsys.readouterr().out.startswith("tpg #(H_ACTIVE = 16, V_ACTIVE = 8)\n")


@pytest.mark.parametrize(("args", "message"), [
    (["vpipe_top.yaml", "axis_rag"], "error: no module 'axis_rag' (did you mean axis_reg"),
    (["nothing.yaml"], "error: no such design: neither "),
    (["nothing.f"], "error: file list not found: "),
])
def test_errors(workdir: Path, args: list[str], message: str, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["modules", str(workdir / args[0]), *args[1:]]) == 1
    assert capsys.readouterr().err.startswith(message)


def test_nothing_is_written(workdir: Path) -> None:
    before = {p: p.read_bytes() for p in workdir.rglob("*") if p.is_file()}
    assert main(["modules", str(workdir / "vpipe_top.yaml")]) == 0
    assert {p: p.read_bytes() for p in workdir.rglob("*") if p.is_file()} == before

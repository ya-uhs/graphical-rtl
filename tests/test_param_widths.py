"""Ports whose width depends on a parameter of the top."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

from graphical_rtl.check import DesignError, Resolved, other_values, resolve
from graphical_rtl.cli import main
from graphical_rtl.generate import generate_sv
from graphical_rtl.importer import import_drawio
from graphical_rtl.schema import names_in, replace_names
from graphical_rtl.svlib import SvLibrary
from graphical_rtl.yamlio import load_design

verilator = pytest.mark.skipif(shutil.which("verilator") is None, reason="verilator not installed")

SV = """
package p; localparam int AW = 5; typedef enum logic [1:0] {A, B} e_t; endpackage
interface bus_if #(parameter int DW = 8) (); logic [DW-1:0] d; modport src (output d); modport dst (input d); endinterface
module g #(parameter int W = 8) (input logic [W-1:0] d, output logic [W-1:0] q); assign q = d; endmodule
module g8 (input logic [7:0] d, output logic [7:0] q); assign q = d; endmodule
module g1 (input logic d, output logic q); assign q = d; endmodule
module strb #(parameter int DW = 32, localparam int KW = DW/8)
  (input logic [DW-1:0] d, output logic [KW-1:0] k); assign k = {KW{d[0]}}; endmodule
module ty #(parameter int W = 8, parameter type T = logic [W-1:0]) (input T d, output T q); assign q = d; endmodule
module arr #(parameter int W = 8, parameter int N = 4)
  (input logic [W-1:0] d, output logic [W-1:0] q [0:3], output logic [7:0] r [0:N-1]);
  assign q = '{4{d}}; assign r = '{N{8'h0}};
endmodule
module imp import p::*; #(parameter int W = 8) (input logic [W+AW-1:0] d, output logic [W+AW-1:0] q); assign q = d; endmodule
module loc #(parameter int W = 8) (input logic [W-1:0] d, output logic q);
  localparam int Q = W; assign q = ^d; endmodule
module bsrc #(parameter int DW = 8) (input logic [DW-1:0] d, bus_if.src m); assign m.d = d; endmodule
module bdst #(parameter int DW = 8) (bus_if.dst s, output logic [DW-1:0] q); assign q = s.d; endmodule
module bhalf #(parameter int N = 1, localparam int DW = N*8) (input logic d, bus_if.src m); assign m.d = {DW{d}}; endmodule
module e2 #(parameter int W = 8) (input p::e_t m, input logic [W-1:0] d, output logic q); assign q = ^d ^ m[0]; endmodule
"""


@pytest.fixture()
def here(tmp_path: Path) -> Path:
    (tmp_path / "low.sv").write_text(SV)
    (tmp_path / "low.f").write_text("low.sv\n")
    return tmp_path


def _write(here: Path, ports: str, nodes: str, params: str = "W: 8") -> Path:
    p = here / "t.yaml"
    p.write_text(f"top: t\nfilelist: low.f\nparameters: {{{params}}}\nports:\n{ports}nodes:\n{nodes or '  {}'}")
    return p


def _ok(here: Path, ports: str, nodes: str, params: str = "W: 8") -> tuple[Resolved, str]:
    d = load_design(_write(here, ports, nodes, params))
    lib = SvLibrary.load(here, d.filelist)
    res = resolve(d, lib)
    sv = generate_sv(res)
    for k in (1, 2, 4):  # what it says holds for other values, too
        other = sv
        for n, v in d.parameters.items():
            other, count = re.subn(rf"(parameter int {n} *= )\d+", rf"\g<1>{v * k}", other)
            assert count == 1
        assert lib.check_top(other, "t.sv", "t") == []
    return res, re.sub(" +", " ", sv)


def _bad(here: Path, ports: str, nodes: str, params: str = "W: 8") -> list[str]:
    d = load_design(_write(here, ports, nodes, params))
    with pytest.raises(DesignError) as e:
        resolve(d, SvLibrary.load(here, d.filelist))
    return [i.msg for i in e.value.issues]


def _g(name: str, w: str, d: str, module: str = "g", par: str = "W") -> str:
    return f'  {name}: {{kind: block, module: {module}, params: {{{par}: "{w}"}}, connect: {{d: "{d}"}}}}\n'


IO = "  a: {dir: input}\n  y: {dir: output, from: u_g.q}\n"


def test_ports_and_nets(here: Path) -> None:
    _res, sv = _ok(here, "  a: {dir: input}\n  y: {dir: output, from: u_2.q}\n", _g("u_1", "W", "a") + _g("u_2", "W", "u_1.q"))
    assert "input logic [W-1:0] a" in sv and "output logic [W-1:0] y" in sv
    assert "logic [W-1:0] u_1__q;" in sv and "g #(.W(W)) u_1 (" in sv


def test_a_calculation(here: Path) -> None:
    _res, sv = _ok(here, "  a: {dir: input}\n  y: {dir: output, from: u_g.q}\n", _g("u_g", "W*2+1", "a"))
    assert "input logic [(W*2+1)-1:0] a" in sv and "#(.W(W*2+1))" in sv


def test_what_the_module_calculates(here: Path) -> None:
    _res, sv = _ok(here, "  a: {dir: input}\n  k: {dir: output, from: u_s.k}\n", _g("u_s", "W", "a", "strb", "DW"), "W: 32")
    assert "output logic [(W/8)-1:0] k" in sv


def test_type_parameters(here: Path) -> None:
    _res, sv = _ok(here, "  a: {dir: input}\n  y: {dir: output, from: u_2.q}\n", _g("u_1", "W", "a", "ty")
                   + "  u_2: {kind: block, module: ty, params: {T: \"logic [W-1:0]\"}, connect: {d: u_1.q}}\n")
    assert "input logic [W-1:0] a" in sv and "ty #(.T(logic [W-1:0])) u_2" in sv and "output logic [W-1:0] y" in sv


def test_a_parameter_of_the_same_name_is_not_expanded_twice(here: Path) -> None:
    (here / "low.sv").write_text(SV + """
module q #(parameter W = 4, parameter V = W+1, localparam U = V*2, localparam X = U+W)
  (input logic [V-1:0] a, output logic [X-1:0] b); assign b = {X{a[0]}}; endmodule
""")
    _res, sv = _ok(here, "  a: {dir: input}\n  b: {dir: output, from: u_q.b}\n",
                   '  u_q: {kind: block, module: q, params: {W: "W*2"}, connect: {a: a}}\n')
    assert "input logic [((W*2)+1)-1:0] a" in sv and "output logic [((((W*2)+1)*2)+(W*2))-1:0] b" in sv


def test_arrays_of_that_width(here: Path) -> None:
    _res, sv = _ok(here, "  a: {dir: input}\n  q: {dir: output, from: u_g.q}\n",
                   "  u_g: {kind: block, module: arr, params: {W: W}, unused: [r], connect: {d: a}}\n")
    assert "output logic [W-1:0] q [0:3]" in sv and "logic [7:0] u_g__r [0:3];" in sv


def test_how_many_elements_cannot_depend_on_it(here: Path) -> None:
    out = _bad(here, "  a: {dir: input}\n  q: {dir: output, from: u_g.q}\n",
               "  u_g: {kind: block, module: arr, params: {N: W}, unused: [r], connect: {d: a}}\n")
    assert out == ["u_g.r: its type depends on a top-level parameter in a way that cannot be written in the top "
                   "('logic [7:0]'): pass a literal value instead"]


def test_names_that_only_the_module_knows(here: Path) -> None:
    out = _bad(here, "  a: {dir: input}\n  y: {dir: output, from: u_g.q}\n", _g("u_g", "W", "a", "imp"))
    assert [m for m in out if m.startswith("u_g.d: its type depends on") and "'logic [W+AW-1:0]'" in m]


def test_an_explicit_type(here: Path) -> None:
    res, sv = _ok(here, '  a: {dir: input, type: "logic  [W-1:0]"}\n  y: {dir: output, from: u_g.q}\n', _g("u_g", "W", "a"))
    assert "input logic [W-1:0] a" in sv and res.port_types["a"].width == 8


def test_an_explicit_type_without_the_parameter_is_as_it_was(here: Path) -> None:
    _res, sv = _ok(here, '  a: {dir: input, type: "logic [7:0]"}\n  y: {dir: output, from: u_g.q}\n', _g("u_g", "8", "a"))
    assert "input logic [7:0] a" in sv


@pytest.mark.parametrize(("typ", "w", "message"), [
    ("logic [7:0]", "W", "u_g.d: width mismatch: a -> u_g.d (8 vs 9 bits when W = 9)"),
    ("logic [W:0]", "W", "u_g.d: width mismatch: a -> u_g.d (9 vs 8 bits)"),
    ("logic [W-1:0]", "8", "u_g.d: width mismatch: a -> u_g.d (9 vs 8 bits when W = 9)"),
    ("logic [2*W-1:0]", "W+8", "u_g.d: width mismatch: a -> u_g.d (18 vs 17 bits when W = 9)"),
    ("logic [X-1:0]", "W", "a: use of undeclared identifier 'X'"),
])
def test_equal_only_by_chance(here: Path, typ: str, w: str, message: str) -> None:
    out = _bad(here, f'  a: {{dir: input, type: "{typ}"}}\n  y: {{dir: output, from: u_g.q}}\n', _g("u_g", w, "a"))
    assert out[0] == message, out


def test_two_parameters_that_happen_to_be_equal(here: Path) -> None:
    out = _bad(here, "  a: {dir: input}\n  y: {dir: output, from: u_2.q}\n", _g("u_1", "W", "a") + _g("u_2", "V", "u_1.q"),
               "W: 8, V: 8")
    assert out == ["u_2.d: width mismatch: u_1.q -> u_2.d (9 vs 11 bits when W = 9, V = 11)"]


def test_two_parameters_that_differ_by_a_constant(here: Path) -> None:
    out = _bad(here, "  a: {dir: input}\n  y: {dir: output, from: u_2.q}\n", _g("u_1", "W+2", "a") + _g("u_2", "V", "u_1.q"),
               "W: 8, V: 10")
    assert len(out) == 1 and "bits when W = " in out[0]


def test_the_values_that_are_tried() -> None:
    for vals in other_values({"A": 8, "B": 8, "C": 16}):
        assert len(set(vals.values())) == 3 and vals["A"] != 8
    a, b = other_values({"A": 8, "B": 10})
    assert a["B"] - a["A"] != 2 and b["B"] - b["A"] != 2 and b["B"] - b["A"] != a["B"] - a["A"]


def test_the_same_in_other_words(here: Path) -> None:
    _res, sv = _ok(here, "  a: {dir: input}\n  y: {dir: output, from: u_2.q}\n  z: {dir: output, from: u_1.q}\n",
                   _g("u_1", "(W*2)/2", "a") + _g("u_2", "W", "a"))
    assert "input logic [W-1:0] a" in sv


def test_one_port_to_pins_that_only_agree_now(here: Path) -> None:
    out = _bad(here, "  a: {dir: input}\n  y: {dir: output, from: u_2.q}\n  z: {dir: output, from: u_1.q}\n",
               _g("u_1", "8", "a") + _g("u_2", "W", "a"))
    assert out[0] == "port 'a': connected pins have different types (logic [7:0], logic [W-1:0]); give 'type'"


@pytest.mark.parametrize(("const", "ok"), [("'0", True), ("'1", True), ("8'h00", False), ("4'h0", False)])
def test_constants(here: Path, const: str, ok: bool) -> None:
    ports = "  y: {dir: output, from: u_g.q}\n"
    if ok:
        _ok(here, ports, _g("u_g", "W", const))
    else:
        out = _bad(here, ports, _g("u_g", "W", const))
        assert out == ["u_g.d: width mismatch: constant 8'h00 is 8 bits, u_g.d is not (8 vs 9 bits when W = 9); "
                       "'0 and '1 fit any width" if const == "8'h00" else
                       "u_g.d: width mismatch: constant 4'h0 is 4 bits, u_g.d is 8 bits"]


def test_bits(here: Path) -> None:
    _res, sv = _ok(here, "  a: {dir: input}\n  y: {dir: output, from: u_g.q}\n  h: {dir: output, from: 'u_g.q[W/2-1:0]'}\n"
                   "  m: {dir: output, from: 'u_g.q[W-1:W/2]'}\n  n: {dir: output, from: 'u_g.q[3:0]'}\n"
                   "  o: {dir: output, from: u_o.q}\n", _g("u_g", "W", "a") + _g("u_o", "W/2", "u_g.q[W/2-1:0]"))
    assert "output logic [W/2-1:0] h" in sv and "output logic [(W-1)-(W/2):0] m" in sv
    assert "output logic [3:0] n" in sv and ".d (y[W/2-1:0])" in sv


def test_bits_that_only_fit_now(here: Path) -> None:
    out = _bad(here, "  a: {dir: input}\n  y: {dir: output, from: u_8.q}\n  q: {dir: output, from: u_g.q}\n",
               _g("u_g", "W", "a") + '  u_8: {kind: block, module: g8, connect: {d: "u_g.q[W-1:0]"}}\n')
    assert out == ["u_8.d: width mismatch: u_g.q[W-1:0] -> u_8.d (9 vs 8 bits when W = 9)"]


def test_only_the_bits_depend_on_it(here: Path) -> None:
    out = _bad(here, '  a: {dir: input, type: "logic [31:0]"}\n  y: {dir: output, from: u_8.q}\n',
               '  u_8: {kind: block, module: g8, connect: {d: "a[W-1:0]"}}\n')
    assert out == ["u_8.d: width mismatch: a[W-1:0] -> u_8.d (9 vs 8 bits when W = 9)"]


def test_concat(here: Path) -> None:
    _res, sv = _ok(here, "  a: {dir: input}\n  c: {dir: output, from: u_cat.y}\n  w: {dir: output, from: u_w.q}\n"
                   "  v: {dir: output, from: u_v.y}\n",
                   '  u_cat: {kind: concat, inputs: [a, "4\'h0", "a[W/2-1:0]", "a[0]"]}\n'
                   + _g("u_w", "W+W/2+5", "u_cat.y") + "  u_v: {kind: concat, inputs: [u_cat.y, u_cat.y]}\n"
                   + _g("u_g", "W", "a").replace("connect", "unused: [q], connect"))
    assert "output logic [W+(W/2)+5-1:0] c" in sv and "output logic [(W+(W/2)+5)+(W+(W/2)+5)-1:0] v" in sv


def test_a_concat_of_several_dimensions(here: Path) -> None:
    (here / "low.sv").write_text(SV + "module md #(parameter int W = 8) (input logic [W-1:0] d, output logic [3:0][W-1:0] q, "
                                 "output logic [W-1:0][1:0] r); assign q = {4{d}}; assign r = {2{d}}; endmodule\n")
    _res, sv = _ok(here, "  a: {dir: input}\n  c: {dir: output, from: u_cat.y}\n", _g("u_g", "W", "a", "md")
                   + "  u_cat: {kind: concat, inputs: [u_g.q, u_g.r, u_g.r]}\n")
    assert ("output logic [$bits(logic [3:0][W-1:0])+$bits(logic [W-1:0][1:0])+$bits(logic [W-1:0][1:0])-1:0] c" in sv)


def test_a_concat_that_only_fits_now(here: Path) -> None:
    out = _bad(here, "  a: {dir: input}\n  y: {dir: output, from: u_g.q}\n  z: {dir: output, from: u_1.q}\n",
               _g("u_g", "W", "a") + '  u_cat: {kind: concat, inputs: [u_g.q, "8\'h0"]}\n' + _g("u_1", "16", "u_cat.y"))
    assert out == ["u_1.d: width mismatch: u_cat.y -> u_1.d (17 vs 16 bits when W = 9)"]


def test_the_concat_says_how_many_bits(here: Path) -> None:
    p = _write(here, "  a: {dir: input}\n  c: {dir: output, from: u_cat.y}\n  y: {dir: output, from: u_g.q}\n",
               _g("u_g", "W", "a") + '  u_cat: {kind: concat, inputs: [u_g.q, "a[0]", "a[W/2-1:0]"]}\n')
    assert main(["generate", str(p), "-o", str(here / "gen")]) == 0
    assert re.findall(r'bits="([^"]*)"', p.with_suffix(".drawio").read_text()) == ["W bits", "1 bit", "(W/2) bits"]


def test_interfaces_take_the_parameter_along(here: Path) -> None:
    _res, sv = _ok(here, "  a: {dir: input}\n  y: {dir: output, from: u_d.q}\n", _g("u_s", "W", "a", "bsrc", "DW")
                   + "  u_d: {kind: block, module: bdst, params: {DW: W}, connect: {s: u_s.m}}\n")
    assert "bus_if #(.DW(W)) u_s__m ();" in sv


def test_an_interface_that_only_fits_now(here: Path) -> None:
    out = _bad(here, "  a: {dir: input}\n  y: {dir: output, from: u_d.q}\n", _g("u_s", "W", "a", "bsrc", "DW")
               + "  u_d: {kind: block, module: bdst, params: {DW: 8}, connect: {s: u_s.m}}\n")
    assert out == ["u_d.s: bus_if has DW=9 (from u_s.m) but u_d has DW=8 when W = 9"]


def test_an_interface_parameter_that_the_module_calculates(here: Path) -> None:
    out = _bad(here, "  a: {dir: input}\n  y: {dir: output, from: u_d.q}\n", _g("u_s", "N", "a", "bhalf", "N")
               + "  u_d: {kind: block, module: bdst, params: {DW: \"N*8\"}, connect: {s: u_s.m}}\n", "N: 1")
    assert out == ["u_s.m: bus_if has the parameter DW, which u_s calculates from a top-level parameter: set DW there"]


@pytest.mark.parametrize(("value", "message"), [
    ("V", "u_g: parameter W: 'V' is not a top-level parameter"),
    ("WW", "u_g: parameter W: 'WW' is not a top-level parameter (did you mean W?)"),
    ("W*V", "u_g: parameter W: 'V' is not a top-level parameter"),
    ("W;", "u_g: parameter W: 'W;' is not a literal, a top parameter or a calculation"),
    ("(W", "u_g: parameter W: '(W' is not a literal, a top parameter or a calculation"),
])
def test_wrong_calculations(here: Path, value: str, message: str) -> None:
    assert _bad(here, IO, _g("u_g", value, "a"))[0] == message


@pytest.mark.parametrize("value", ["$clog2(W)", "p::AW", "16", "8'h10", "(W+1)*2", "W / 2"])
def test_good_values(here: Path, value: str) -> None:
    _ok(here, IO, _g("u_g", value, "a"))


def test_a_parameter_that_no_port_depends_on(here: Path) -> None:
    """As before: the types are not touched."""
    (here / "low.sv").write_text(SV + "module n #(parameter int N = 4) (input logic [7:0] d, output logic q); "
                                 "assign q = d[0] ^ (N > 2); endmodule\n")
    _res, sv = _ok(here, "  a: {dir: input}\n  y: {dir: output, from: u_g.q}\n", _g("u_g", "W", "a", "n", "N"))
    assert "input logic [7:0] a" in sv and "#(.N(W))" in sv


def test_an_enum_next_to_it(here: Path) -> None:
    res, sv = _ok(here, "  a: {dir: input}\n  m: {dir: input}\n  y: {dir: output, from: u_g.q}\n",
                  "  u_g: {kind: block, module: e2, params: {W: W}, connect: {d: a, m: m}}\n")
    assert "input p::e_t m" in sv and res.port_types["m"].at == ()


def test_one_bit_for_now(here: Path) -> None:
    """[W-1:0] of one bit stays a vector of W."""
    _res, sv = _ok(here, IO, _g("u_g", "W", "a"), "W: 1")
    assert "input logic [W-1:0] a" in sv
    out = _bad(here, "  a: {dir: input, type: logic}\n  y: {dir: output, from: u_g.q}\n", _g("u_g", "W", "a"), "W: 1")
    assert out == ["u_g.d: width mismatch: a -> u_g.d (1 vs 2 bits when W = 2)"]


def test_there_and_back(here: Path) -> None:
    p = _write(here, "  a: {dir: input}\n  y: {dir: output, from: u_g.q}\n  t: {dir: input, type: \"logic [W-1:0]\"}\n"
               "  z: {dir: output, from: t}\n", _g("u_g", "W*2", "a"))
    assert main(["generate", str(p), "-o", str(here / "gen")]) == 0
    imp = import_drawio(p.with_suffix(".drawio").read_text(), here)
    d = load_design(p)
    assert imp.design.nodes == d.nodes and imp.design.ports == d.ports and imp.design.parameters == d.parameters
    assert 'tooltip="logic [(W*2)-1:0]"' in p.with_suffix(".drawio").read_text()


@verilator
@pytest.mark.parametrize("w", [8, 16, 40])
def test_lint_with_other_values(here: Path, w: int) -> None:
    p = _write(here, "  a: {dir: input}\n  y: {dir: output, from: u_2.q}\n  k: {dir: output, from: u_s.k}\n"
               "  c: {dir: output, from: u_cat.y}\n  h: {dir: output, from: 'u_1.q[W-1:W/2]'}\n",
               _g("u_1", "W", "a") + _g("u_2", "W*2+2", "u_cat.y") + _g("u_s", "W", "u_1.q", "strb", "DW")
               + '  u_cat: {kind: concat, inputs: [u_1.q, "2\'b01", a]}\n')
    assert main(["generate", str(p), "-o", str(here / "gen")]) == 0
    r = subprocess.run(["verilator", "--lint-only", "-Wall", "-Wno-DECLFILENAME", "-Wno-UNUSEDSIGNAL", "-Wno-UNUSEDPARAM",
                        "--top-module", "t", f"-GW={w}", "-F", str(here / "gen" / "t.f")], cwd=here, capture_output=True, text=True, check=False)
    assert r.returncode == 0 and "%Warning" not in r.stderr, r.stderr


def test_names_in_expressions() -> None:
    assert names_in("$clog2(DEPTH)+W*pkg::X - 8'hFF + a.b") == ["DEPTH", "W", "a"]
    assert replace_names("W+WW+W", {"W": "(X+1)"}) == "(X+1)+WW+(X+1)"

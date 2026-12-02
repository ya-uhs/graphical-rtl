"""Parts of signals (u_cam.px.r, ctrl[5:0]) and concats ({a, b})."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

from graphical_rtl.check import DesignError, Resolved, resolve
from graphical_rtl.cli import main
from graphical_rtl.drawio import Cell, merge_style, page_model, read_cells, read_pages
from graphical_rtl.generate import generate_sv
from graphical_rtl.importer import ImportFailed, import_drawio
from graphical_rtl.schema import (
    ConcatNode,
    Design,
    PinRef,
    PortRef,
    parse_select,
    parse_source,
    split_select,
)
from graphical_rtl.svlib import SvLibrary
from graphical_rtl.yamlio import load_design

verilator = pytest.mark.skipif(shutil.which("verilator") is None, reason="verilator not installed")

SV = """
package p;
  typedef enum logic [1:0] {A, B} e_t;
  typedef struct packed {logic [7:0] r; logic [7:0] g; logic [3:0] [1:0] b;} rgb_t;
endpackage
interface bus_if; logic [7:0] d; modport src (output d); modport dst (input d); endinterface
module cam (input logic clk, output p::rgb_t px, output p::e_t mode, output logic [7:0] mem [0:3]);
  assign px = {24{clk}}; assign mode = p::A; assign mem = '{4{{8{clk}}}};
endmodule
module g8 (input logic [7:0] d, output logic [7:0] q); assign q = d; endmodule
module g4 (input logic [3:0] d, output logic [3:0] q); assign q = d; endmodule
module g1 (input logic d, output logic q); assign q = d; endmodule
module ge (input p::e_t d, output logic q); assign q = d == p::B; endmodule
module gb (input logic [1:0] d, output logic q); assign q = ^d; endmodule
module bsrc (bus_if.src m); assign m.d = '0; endmodule
module bdst (bus_if.dst s, output logic [7:0] q); assign q = s.d; endmodule
"""

CAM = "  u_cam: {kind: block, module: cam, unused: [mode, mem], connect: {clk: clk}}\n"


@pytest.fixture()
def here(tmp_path: Path) -> Path:
    (tmp_path / "low.sv").write_text(SV)
    (tmp_path / "low.f").write_text("low.sv\n")
    return tmp_path


def _write(here: Path, ports: str, nodes: str, head: str = "") -> Path:
    p = here / "t.yaml"
    p.write_text(f"top: t\nfilelist: low.f\n{head}ports:\n{ports}nodes:\n{nodes or '  {}'}")
    return p


def _design(here: Path, ports: str, nodes: str, head: str = "") -> tuple[Design, SvLibrary]:
    d = load_design(_write(here, ports, nodes, head))
    return d, SvLibrary.load(here, d.filelist)


def _ok(here: Path, ports: str, nodes: str, head: str = "") -> tuple[Resolved, str]:
    d, lib = _design(here, ports, nodes, head)
    res = resolve(d, lib)
    sv = generate_sv(res)
    assert lib.check_top(sv, "t.sv", "t") == []
    return res, sv


def _bad(here: Path, ports: str, nodes: str, head: str = "") -> list[str]:
    d, lib = _design(here, ports, nodes, head)
    with pytest.raises(DesignError) as e:
        resolve(d, lib)
    return [i.msg for i in e.value.issues]


def _gen(p: Path, code: int = 0) -> Path:
    assert main(["generate", str(p), "-o", str(p.parent / "gen")]) == code
    return p.parent / "gen" / "t.sv"


def _cells(p: Path) -> dict[str, Cell]:
    return {c.id: c for c in read_cells(page_model(read_pages(p.with_suffix(".drawio").read_text())[0]))}


def _edit(p: Path, old: str, new: str, count: int = 1) -> None:
    f = p.with_suffix(".drawio")
    s = f.read_text()
    assert s.count(old) == count, (old, s.count(old))
    f.write_text(s.replace(old, new))


# -- what is written ------------------------------------------------------------


def test_sources_with_a_part() -> None:
    s = parse_source("~u_cam.px.r[3:0]")
    assert s.ref == PinRef("u_cam", "px") and s.invert and s.select == ".r[3:0]" and str(s) == "~u_cam.px.r[3:0]"
    s = parse_source("ctrl[ 5 : 0 ]")
    assert s.ref == PortRef("ctrl") and s.select == "[5:0]" and not s.invert
    assert parse_source("px.r").ref == PinRef("px", "r")
    s = parse_source("px.r", {"px"})
    assert s.ref == PortRef("px") and s.select == ".r"
    assert parse_source("a[$clog2(W)-1:0]").select == "[$clog2(W)-1:0]"


def test_a_part_by_itself() -> None:
    assert parse_select(" [7 : 0] ") == "[7:0]" and parse_select(".r [1]") == ".r[1]"
    assert split_select("ctrl[5:0]") == ("ctrl", "[5:0]") and split_select(" clk ") == ("clk", "")
    for bad in ("7:0", "valid", "[]", "[(1]", ".", "", "[1] x", "[a;b]"):
        with pytest.raises(ValueError):
            parse_select(bad)
    with pytest.raises(ValueError):
        split_select("clk x")


# -- parts of signals -----------------------------------------------------------


def test_fields_and_bits_of_a_pin(here: Path) -> None:
    res, sv = _ok(here, "  clk: {dir: input}\n  o: {dir: output, from: u_b.q}\n", CAM
                  + "  u_r: {kind: block, module: g8, unused: [q], connect: {d: u_cam.px.r}}\n"
                  '  u_g: {kind: block, module: g8, unused: [q], connect: {d: "~u_cam.px.g"}}\n'
                  '  u_h: {kind: block, module: g4, unused: [q], connect: {d: "u_cam.px.r[7:4]"}}\n'
                  '  u_b: {kind: block, module: g1, connect: {d: "u_cam.px[3]"}}\n'
                  '  u_p: {kind: block, module: gb, unused: [q], connect: {d: "u_cam.px.b[2]"}}\n')
    for text in (".d (u_cam__px.r)", ".d (~u_cam__px.g)", ".d (u_cam__px.r[7:4])", ".d (u_cam__px[3])",
                 ".d (u_cam__px.b[2])"):
        assert text in sv
    assert res.fanout["u_cam.px"] == ["u_r.d", "u_g.d", "u_h.d", "u_b.d", "u_p.d"]
    assert res.selects["u_h.d"].width == 4


def test_a_whole_enum_field_keeps_its_type(here: Path) -> None:
    assert "width mismatch: u_cam.px.b[0] -> u_e.d (logic [1:0] vs p::e_t)" in "\n".join(_bad(
        here, "  clk: {dir: input}\n  o: {dir: output, from: u_e.q}\n",
        CAM + '  u_e: {kind: block, module: ge, connect: {d: "u_cam.px.b[0]"}}\n'))


def test_a_driver_that_is_also_an_output_port(here: Path) -> None:
    """The port carries the whole signal; only the other wire takes a part."""
    _res, sv = _ok(here, "  d: {dir: input}\n  o: {dir: output, from: u_a.q}\n  n: {dir: output, from: 'u_a.q[0]'}\n"
                   "  h: {dir: output, from: u_b.q}\n",
                   "  u_a: {kind: block, module: g8, connect: {d: d}}\n"
                   '  u_b: {kind: block, module: g4, connect: {d: "u_a.q[7:4]"}}\n')
    assert ".q (o)" in sv and "assign n = o[0];" in sv and ".d (o[7:4])" in sv


def test_only_a_part_goes_out(here: Path) -> None:
    _res, sv = _ok(here, "  d: {dir: input}\n  n: {dir: output, from: 'u_a.q[0]'}\n",
                   "  u_a: {kind: block, module: g8, connect: {d: d}}\n")
    assert ".q (u_a__q)" in sv and "assign n = u_a__q[0];" in sv


@pytest.mark.parametrize(("source", "message"), [
    ("u_cam.px.x", "no member named 'x'"),
    ("u_cam.px[24]", "cannot refer to element 24"),
    ("u_cam.px[25:18]", "cannot select range of [25:18]"),
    ("u_cam.px[0:7]", "is reversed"),
    ("u_cam.px[X:0]", "undeclared identifier 'X'"),
    ("u_cam.px.r[3:0]", "width mismatch: u_cam.px.r[3:0] -> u_r.d (4 vs 8 bits)"),
    ("u_cam.py.r", "'cam' has no port 'py'"),
    ("clk.r", "invalid member access"),
    ("clk[0]", "scalar type cannot be indexed"),
    ("clq[0]", "no top-level port 'clq' (did you mean clk?)"),
])
def test_wrong_parts(here: Path, source: str, message: str) -> None:
    out = _bad(here, "  clk: {dir: input}\n  o: {dir: output, from: u_r.q}\n",
               CAM + f'  u_r: {{kind: block, module: g8, connect: {{d: "{source}"}}}}\n')
    assert any(message in m for m in out), out
    assert any(m.startswith("u_r.d: ") for m in out), out


def test_no_part_of_an_interface(here: Path) -> None:
    out = _bad(here, "  o: {dir: output, from: u_r.q}\n  p: {dir: output, from: u_d.q}\n",
               "  u_s: {kind: block, module: bsrc, connect: {}}\n"
               "  u_d: {kind: block, module: bdst, connect: {s: u_s.m}}\n"
               "  u_r: {kind: block, module: g8, connect: {d: u_s.m.d}}\n")
    assert out == ["u_r.d: u_s.m.d: cannot take a part of the interface bus_if.src"]


# -- concats --------------------------------------------------------------------

PORTS = ('  a: {dir: input, type: logic}\n  c: {dir: input, type: "logic [7:0]"}\n'
         "  o: {dir: output, from: u_r.q}\n")
REG = "  u_r: {kind: block, module: g8, connect: {d: u_cat.y}}\n"


def test_concat(here: Path) -> None:
    res, sv = _ok(here, PORTS, REG + '  u_cat: {kind: concat, inputs: [a, "~a", "c[5:0]"]}\n')
    assert ".d ({a, ~a, c[5:0]})" in sv and "u_cat" not in sv
    assert [p.width for p in res.pins["u_cat"].values()] == [1, 1, 6, 8]


def test_constants_fields_and_enums_in_a_concat(here: Path) -> None:
    _res, sv = _ok(here, "  clk: {dir: input}\n  o: {dir: output, from: u_cat.y}\n",
                   "  u_cam: {kind: block, module: cam, unused: [mem], connect: {clk: clk}}\n"
                   "  u_cat: {kind: concat, inputs: [\"4'h5\", u_cam.mode, u_cam.px.r]}\n")
    assert "assign o = {4'h5, u_cam__mode, u_cam__px.r};" in sv
    assert "output logic [13:0] o" in re.sub(" +", " ", sv)


def test_a_concat_of_concats_in_any_order(here: Path) -> None:
    _res, sv = _ok(here, PORTS, REG + "  u_cat: {kind: concat, inputs: [u_hi.y, u_lo.y]}\n"
                   '  u_lo: {kind: concat, inputs: ["c[1:0]", "c[7:6]"]}\n'
                   '  u_hi: {kind: concat, inputs: [u_x.y, a, a]}\n'
                   '  u_x: {kind: concat, inputs: [a, a]}\n')
    assert ".d ({{{a, a}, a, a}, {c[1:0], c[7:6]}})" in sv


def test_a_concat_to_several_places_and_inverted(here: Path) -> None:
    _res, sv = _ok(here, PORTS + "  p: {dir: output, from: u_s.q}\n", REG
                   + '  u_cat: {kind: concat, inputs: [a, "c[6:0]"]}\n'
                   '  u_s: {kind: block, module: g8, connect: {d: "~u_cat.y"}}\n')
    assert ".d ({a, c[6:0]})" in sv and ".d (~{a, c[6:0]})" in sv


@pytest.mark.parametrize(("inputs", "message"), [
    ('[a, "c[5:0]"]', "u_r.d: width mismatch: u_cat.y -> u_r.d (7 vs 8 bits)"),
    ("[c]", "u_cat: a concat needs two inputs or more"),
    ("[]", "u_cat: a concat needs two inputs or more"),
    ("[c, '']", "u_cat.in2: input is not connected"),
    ("[c, \"'0\"]", "u_cat.in2: '0 has no width: a concat needs a sized constant (e.g. 4'h0)"),
    ('[c, "c[9:8]"]', "u_cat.in2: c[9:8]: cannot select range of [9:8] from 'logic[7:0]'"),
    ("[c, u_cat.y]", "u_cat.in2: the concats feed each other in a loop"),
    ("[c, u_cam.mem]", "u_cat.in2: cannot join logic [7:0] [0:3] with other signals"),
    ('[c, "~u_cam.mode"]', "u_cat.in2: cannot invert p::e_t"),
    ("[c, u_cat.z]", "u_cat.in2: 'u_cat' is a concat: its output is u_cat.y"),
    ("[c, dd]", "u_cat.in2: no top-level port 'dd'"),
])
def test_wrong_concats(here: Path, inputs: str, message: str) -> None:
    out = _bad(here, PORTS + "  clk: {dir: input}\n", REG
               + "  u_cam: {kind: block, module: cam, unused: [mem, mode, px], connect: {clk: clk}}\n"
               + f"  u_cat: {{kind: concat, inputs: {inputs}}}\n")
    assert message in out, out
    assert not [m for m in out if "cannot infer" in m or "(0 vs" in m], out


@verilator
def test_lint(here: Path) -> None:
    p = _write(here, PORTS + "  clk: {dir: input}\n  w: {dir: output, from: u_big.y}\n", REG + CAM
               + '  u_cat: {kind: concat, inputs: [a, "~a", "c[5:0]"]}\n'
               "  u_big: {kind: concat, inputs: [\"4'h5\", u_cam.px.g, \"u_cam.px.b[1]\", u_cat.y]}\n")
    sv = _gen(p)
    r = subprocess.run(["verilator", "--lint-only", "-Wall", "-Wno-DECLFILENAME", "-Wno-UNUSEDSIGNAL", "--top-module",
                        "t", "-F", str(sv.with_suffix(".f"))], cwd=here, capture_output=True, text=True, check=False)
    assert r.returncode == 0 and "%Warning" not in r.stderr, r.stderr


# -- the diagram ------------------------------------------------------------------

ALL = (PORTS + "  clk: {dir: input}\n  hi: {dir: output, from: \"c[7:4]\"}\n", REG + CAM
       + '  u_cat: {kind: concat, inputs: [a, "~a", "c[5:0]"]}\n'
       '  u_4: {kind: block, module: g4, unused: [q], connect: {d: "~u_cam.px.r[3:0]"}}\n')


def test_there_and_back(here: Path) -> None:
    p = _write(here, *ALL)
    _gen(p)
    imp = import_drawio(p.with_suffix(".drawio").read_text(), here)
    d = load_design(p)
    assert imp.design.ports == d.ports and imp.design.nodes == d.nodes


def test_net_labels_carry_the_part(here: Path) -> None:
    p = _write(here, PORTS, REG + '  u_cat: {kind: concat, inputs: [a, "~a", "c[5:0]"]}\n')
    p.with_suffix(".layout.yaml").write_text("rules: {net_labels: [c, o]}\n")
    _gen(p)
    cells = _cells(p)
    assert cells["label:u_cat.in3"].attrs["name"] == "c[5:0]" and "select:u_cat.in3" not in cells
    imp = import_drawio(p.with_suffix(".drawio").read_text(), here)
    assert imp.design.nodes == load_design(p).nodes
    # typed on the label
    _edit(p, 'name="c[5:0]"', 'name="c[6:1]"')
    _gen(p)
    n = load_design(p).nodes["u_cat"]
    assert isinstance(n, ConcatNode) and n.inputs[2] == "c[6:1]"


def _text_on(p: Path, wire: str, text: str, cid: str = "t1") -> None:
    """As draw.io does it when a wire is double clicked."""
    _edit(p, "</root>", f'<mxCell id="{cid}" value="{text}" style="edgeLabel;html=1;" vertex="1" connectable="0" '
          f'parent="{wire}"><mxGeometry x="0.6" relative="1" as="geometry"><mxPoint as="offset"/></mxGeometry></mxCell></root>')


@pytest.mark.parametrize(("wire", "typed", "message"), [
    ("wire:u_r.d", "valid", ("text on a wire: 'valid' is not a part of a signal (bits [7:0], a bit [3], or a field "
                             ".name). Move notes off the wire  [cell: wire:u_r.d]")),
    ("wire:hi", "[3]", "more than one text on a wire: [7:4], [3]  [cell: select:hi, t1]"),
    ("wire:u_cat.in4", "[1:0]", "constants have no parts: change the value instead  [cell: wire:u_cat.in4]"),
    ("wire:u_4.d", "[9:8]", "u_4.d: c[9:8]: cannot select range of [9:8] from 'logic[7:0]'  [cell: wire:u_4.d]"),
])
def test_wrong_texts_on_wires(here: Path, wire: str, typed: str, message: str) -> None:
    p = _write(here, PORTS + '  hi: {dir: output, from: "c[7:4]"}\n  x: {dir: output, from: u_4.q}\n', REG.replace("g8", "g8")
               + "  u_cat: {kind: concat, inputs: [a, a, \"c[3:0]\", \"2'b01\"]}\n"
               "  u_4: {kind: block, module: gb, connect: {d: \"c[1:0]\"}}\n")
    _gen(p)
    if wire == "wire:u_4.d":
        _edit(p, 'value="[1:0]"', f'value="{typed}"')
    else:
        _text_on(p, wire, typed)
    with pytest.raises(ImportFailed) as e:
        import_drawio(p.with_suffix(".drawio").read_text(), here)
    assert message in e.value.messages, e.value.messages


def test_a_part_on_the_label_and_on_its_wire(here: Path) -> None:
    p = _write(here, PORTS, REG + '  u_cat: {kind: concat, inputs: [a, "~a", "c[5:0]"]}\n')
    p.with_suffix(".layout.yaml").write_text("rules: {net_labels: [c]}\n")
    _gen(p)
    _text_on(p, "wire:u_cat.in3", "[3:0]")
    with pytest.raises(ImportFailed) as e:
        import_drawio(p.with_suffix(".drawio").read_text(), here)
    assert "c[5:0] and [3:0] on its wire: write it in one place  [cell: wire:u_cat.in3, label:u_cat.in3]" in e.value.messages


def _wire(p: Path, source: str, target: str, cid: str = "w") -> None:
    _edit(p, "</root>", f'<mxCell id="{cid}" style="endArrow=block;" edge="1" parent="1" source="{source}" target="{target}">'
          '<mxGeometry relative="1" as="geometry"/></mxCell></root>')


def _junction(p: Path) -> None:
    """c -> junction -> u_8 and u_4"""
    style = merge_style("shape=waypoint;perimeter=centerPerimeter;")
    _edit(p, "</root>", f'<mxCell id="j" style="{style}" vertex="1" parent="1"><mxGeometry x="150" y="150" width="20" '
          'height="20" as="geometry"/></mxCell></root>')
    _edit(p, 'id="wire:u_8.d"', 'id="wire:u_8.d" ')
    s = p.with_suffix(".drawio").read_text()
    for w in ("u_8", "u_4"):
        s = re.sub(rf'(id="wire:{w}\.d"[^>]*source=")port:c"', r'\1j"', s)
    p.with_suffix(".drawio").write_text(s)
    _wire(p, "port:c", "j", "trunk")


def test_a_part_after_a_junction(here: Path) -> None:
    p = _write(here, "  c: {dir: input}\n  x: {dir: output, from: u_8.q}\n  y: {dir: output, from: u_4.q}\n",
               '  u_8: {kind: block, module: g8, connect: {d: c}}\n  u_4: {kind: block, module: g4, connect: {d: "c[3:0]"}}\n')
    _gen(p)
    want = load_design(p).nodes
    _junction(p)
    assert import_drawio(p.with_suffix(".drawio").read_text(), here).design.nodes == want
    _text_on(p, "trunk", "[7:0]")
    with pytest.raises(ImportFailed) as e:
        import_drawio(p.with_suffix(".drawio").read_text(), here)
    assert e.value.messages == ["write the part of a signal on the wire at the input, not before the junction  [cell: trunk]"]

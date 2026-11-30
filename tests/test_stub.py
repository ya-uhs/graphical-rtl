"""Stubs: blocks that are drawn before their module is written."""

from __future__ import annotations

import re
import shutil
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from graphical_rtl.check import DesignError
from graphical_rtl.cli import main
from graphical_rtl.drawio import Cell, page_model, read_cells, read_pages
from graphical_rtl.setup import panel_parts
from graphical_rtl.stubs import Stub, parse_pin, pin_text, stub_sv
from graphical_rtl.sync import Paths, SyncError, run_check, run_generate, sync
from graphical_rtl.tray import tray_members
from graphical_rtl.yamlio import YamlError, load_design_text

verilator = pytest.mark.skipif(shutil.which("verilator") is None, reason="verilator not installed")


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
    assert old in path.read_text(), old
    path.write_text(path.read_text().replace(old, new))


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


@verilator
def test_lint(p: Paths) -> None:
    r = subprocess.run(["verilator", "--lint-only", "-Wall", "-Wno-UNUSEDSIGNAL", "--top-module", "t", "-f", "t.f"],
                       cwd=p.base / "gen", capture_output=True, text=True, timeout=300)
    assert r.returncode == 0 and "%Warning" not in r.stderr, r.stderr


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


def test_pins_are_changed_in_the_diagram(p: Paths) -> None:
    _replace(p.drawio, 'port="din[7:0]"', 'port="samples[11:0]&lt;br&gt;"')  # as typed
    _generate(p)
    assert "samples: input logic [11:0]" in p.yaml.read_text() and "samples: x" in p.yaml.read_text()
    assert "input  logic [11:0] x" in _gen(p, "t.sv")
    assert "input  logic [11:0] samples" in _gen(p, "grtl_stubs/my_filter.sv")


def _pin(block: str, text: str, direction: str, y: int, cid: str) -> str:
    return (f'<object id="{cid}" label="%port%" placeholders="1" grtl="pin" port="{text}" dir="{direction}">'
            f'<mxCell style="" vertex="1" parent="{block}"><mxGeometry x="-5" y="{y}" width="10" height="10" '
            'as="geometry"/></mxCell></object>')


def _wire(a: str, b: str) -> str:
    return (f'<mxCell id="w{a}{b}" edge="1" parent="1" style="" source="{a}" target="{b}">'
            '<mxGeometry relative="1" as="geometry"/></mxCell>')


def test_pin_added_in_the_diagram(p: Paths) -> None:
    _replace(p.drawio, "</root>", _pin("node:u_f", "en", "input", 57, "n1") + _wire("port:clk", "n1") + "</root>")
    _generate(p)
    d = load_design_text(p.yaml.read_text(), "t").nodes["u_f"]
    assert d.kind == "stub" and d.ports["en"] == "input logic" and d.connect["en"] == "clk"
    # a place of its own when the diagram is made again
    assert main(["export", str(p.yaml)]) == 0
    boxes = [c.box for c in _cells(p).values() if c.parent == "node:u_f" and c.attrs.get("dir") == "input"]
    assert len({b.y for b in boxes if b is not None}) == len(boxes) == 3


def test_pin_deleted_in_the_diagram(p: Paths) -> None:
    text = re.sub(r'<object id="pin:u_f\.clk".*?</object>', "", p.drawio.read_text(), flags=re.S)
    text = re.sub(r'<object id="port:clk".*?</object>', "", text, flags=re.S)
    p.drawio.write_text(re.sub(r'<mxCell id="wire:u_f\.clk".*?</mxCell>', "", text, flags=re.S))
    _generate(p)
    assert "clk" not in _gen(p, "grtl_stubs/my_filter.sv") and "clk" not in _gen(p, "t.sv")


@pytest.mark.parametrize("cells,expect", [
    (_pin("node:u_f", "7 bits", "input", 57, "n1"), "'7 bits' is not a port"),
    (_pin("node:u_f", "din", "input", 57, "n1"), "u_f.din: two pins for the same port"),
    (_pin("1", "en", "input", 57, "n1"), r"pin is not inside a block \(drop it on the stub"),
    (_pin("node:u_f", "en", "input", 57, "n1"), "u_f.en: input is not connected"),
])
def test_pins_that_do_not_work(p: Paths, cells: str, expect: str) -> None:
    _replace(p.drawio, "</root>", cells + "</root>")
    before = p.yaml.read_text()
    with pytest.raises(SyncError, match=expect) as ei:
        _generate(p)
    assert "n1" in str(ei.value) and p.yaml.read_text() == before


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


def test_ports_belong_to_stubs_only(p: Paths) -> None:
    _replace(p.yaml, "kind: stub", "kind: block")
    with pytest.raises(YamlError, match="ports"):
        _generate(p)


@pytest.mark.parametrize("decl", ["inout logic", "logic", "input 8 bits", "input logic [7:0"])
def test_bad_declarations(p: Paths, decl: str) -> None:
    _replace(p.yaml, "clk: input\n", f"clk: '{decl}'\n")
    with pytest.raises((YamlError, DesignError)):
        _generate(p)


def test_unknown_type(p: Paths) -> None:
    _replace(p.yaml, "din: input [7:0]", "din: input no_pkg::t")
    with pytest.raises(DesignError, match="<stub my_filter>"):
        _generate(p)


def test_bad_module_name(p: Paths) -> None:
    _replace(p.yaml, "module: my_filter", "module: 'my filter'")
    with pytest.raises(DesignError, match="'my filter' is not a valid module name"):
        _generate(p)


SECOND = """  u_g:
    kind: stub
    module: my_filter
    ports: {clk: input logic, dout: "output logic [15:0]", din: "input logic [7:0]"}
    connect: {clk: clk, din: x}
    unused: [dout]
"""


def test_two_instances(p: Paths) -> None:
    p.yaml.write_text(p.yaml.read_text() + SECOND)
    assert "warning: u_f, u_g: 'my_filter' is a stub" in _generate(p)
    assert _gen(p, "t.f").count("my_filter") == 1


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


def test_stub_next_to_real_modules(workdir: Path) -> None:
    p = Paths.for_design(workdir / "vpipe_top.yaml")
    _replace(p.yaml, "    kind: block\n    module: bright_adj\n", "    kind: stub\n    module: gamma\n    ports:\n"
             "      clk: input\n      rst_n: input\n      offset: input signed [8:0]\n"
             "      s_axis_tdata: input vid_pkg::rgb_t\n      s_axis_tvalid: input\n      s_axis_tuser: input\n"
             "      s_axis_tlast: input\n      s_axis_tready: output\n      m_axis_tdata: output [23:0]\n"
             "      m_axis_tvalid: output\n      m_axis_tuser: output\n      m_axis_tlast: output\n"
             "      m_axis_tready: input\n")
    _generate(p)
    assert "input  vid_pkg::rgb_t   s_axis_tdata" in re.sub(" +", " ", _gen(p, "grtl_stubs/gamma.sv")).replace(
        "input vid_pkg::rgb_t s_axis_tdata", "input  vid_pkg::rgb_t   s_axis_tdata")
    cells = _cells(p)
    inside = tray_members(list(cells.values()))
    assert "gamma" not in {c.attrs.get("module") for c in cells.values() if c.id in inside}
    assert not [m for m in _generate(p) if m.startswith("update")]
    assert 'title": "gamma"' not in (p.base / "vpipe_top.lib.xml").read_text()


def test_interface_port(p: Paths) -> None:
    (p.base / "b_if.sv").write_text("interface b_if; logic [7:0] d; logic r; modport m (output d, input r); "
                                    "modport s (input d, output r); endinterface\n")
    (p.base / "t.f").write_text("b_if.sv\n")
    p.yaml.write_text("top: t\nfilelist: t.f\nports:\n  o: {dir: output, from: u_b.q}\nnodes:\n"
                      "  u_a:\n    kind: stub\n    module: src\n    ports: {m: b_if.m}\n"
                      "  u_b:\n    kind: stub\n    module: dst\n    ports: {s: b_if.s, q: 'output [7:0]'}\n"
                      "    connect: {s: u_a.m}\n")
    p.drawio.unlink()
    _generate(p)
    assert "b_if u_a__m ();" in _gen(p, "t.sv") and "b_if.m m" in re.sub(" +", " ", _gen(p, "grtl_stubs/src.sv"))
    y = p.yaml.read_text()
    assert main(["import", str(p.drawio)]) == 0
    assert "m: b_if.m" in p.yaml.read_text() and "s: b_if.s" in p.yaml.read_text() and y


def test_review_shows_changed_ports(p: Paths, capsys: pytest.CaptureFixture[str]) -> None:
    old = p.base / "old.yaml"
    old.write_text(p.yaml.read_text())
    _replace(p.yaml, "din: input [7:0]", "din: input [3:0]")
    assert main(["diff", str(p.yaml), "--base", str(old), "-o", str(p.base / "gen")]) == 0
    assert "~ node u_f port din: input logic [7:0] -> input logic [3:0]" in capsys.readouterr().out


# -- the part in the panel -----------------------------------------------------------------


def test_part(tmp_path: Path) -> None:
    """As dropped from the panel; typing on it names the module, the instance follows."""
    part = next(q for q in panel_parts() if q.title.startswith("stub"))
    assert main(["new", str(tmp_path / "t"), "--no-open"]) == 0
    p = Paths.for_design(tmp_path / "t.yaml")
    model = part.model.find("root")
    assert model is not None
    cells: list[str] = []
    ids: dict[str, str] = {}
    for e in list(model)[2:]:
        c = ET.fromstring(ET.tostring(e))
        ids[c.get("id", "")] = f"Z{len(ids)}"
        c.set("id", ids[c.get("id", "")])
        m = c.find("mxCell")
        assert m is not None
        m.set("parent", ids.get(m.get("parent", ""), "1"))
        if c.get("grtl") == "stub":
            assert c.get("placeholder") == "module"
            c.set("module", "my_filter<br>")
        cells.append(ET.tostring(c, encoding="unicode"))

    def port(name: str, d: str) -> str:
        return (f'<object id="p{name}" label="%name%" placeholders="1" grtl="port" name="{name}" dir="{d}" type="">'
                '<mxCell style="shape=step;" vertex="1" parent="1"><mxGeometry width="60" height="16" as="geometry"/>'
                '</mxCell></object>')

    _replace(p.drawio, "</root>", "".join(cells) + port("a", "input") + port("y", "output")
             + _wire("pa", "Z1") + _wire("Z2", "py") + "</root>")
    log = _generate(p)
    assert "update: t.drawio: named u_my_filter" in log
    assert "my_filter u_my_filter (" in _gen(p, "t.sv")
    assert load_design_text(p.yaml.read_text(), "t").instances["u_my_filter"].module == "my_filter"


def test_stub_sv_is_plain() -> None:
    assert stub_sv(Stub("m", {"a": "input logic", "y": "output logic [1:0]"})).splitlines()[2:] == [
        "module m (", "  input  logic       a,", "  output logic [1:0] y", ");", "  // TODO", "  assign y = '0;",
        "endmodule"]

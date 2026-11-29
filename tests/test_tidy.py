"""Small comforts: wires drawn backwards, the order of new ports, names of gates,
drawing again on request, and the examples' own checks."""

from __future__ import annotations

import re
import shutil
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from graphical_rtl.cli import main
from graphical_rtl.drawio import Cell, merge_style, page_model, parse_style, read_cells, read_pages
from graphical_rtl.sync import Paths, run_generate, sync

from .conftest import ROOT

verilator = pytest.mark.skipif(shutil.which("verilator") is None, reason="verilator not installed")


def _quiet(_m: str) -> None:
    pass


@pytest.fixture()
def p(workdir: Path) -> Paths:
    paths = Paths.for_design(workdir / "vpipe_top.yaml")
    run_generate(paths.yaml, workdir / "gen", _quiet)
    return paths


def _cells(p: Paths) -> dict[str, Cell]:
    return {c.id: c for c in read_cells(page_model(read_pages(p.drawio.read_text())[0]))}


def _edit(p: Paths, cid: str, swap: bool = False, style: str = "", points: list[tuple[int, int]] | None = None,
          **geometry: float) -> None:
    root = ET.fromstring(p.drawio.read_text())
    e = next(x for x in root.iter() if x.get("id") == cid)
    m = e if e.tag == "mxCell" else e.find("mxCell")
    assert m is not None
    if swap:
        s, t = m.get("source", ""), m.get("target", "")
        m.set("source", t)
        m.set("target", s)
        old = parse_style(m.get("style", ""))
        kept = {k: v for k, v in old.items() if not k.startswith(("exit", "entry", "start", "end", "grtlRoute"))}
        m.set("style", "".join(f"{k}={v};" for k, v in kept.items()) + "exitX=0;exitY=0.5;entryX=1;entryY=0.5;")
    m.set("style", merge_style(m.get("style", ""), style))
    g = m.find("mxGeometry")
    assert g is not None
    for k, v in geometry.items():
        g.set(k, f"{v:g}")
    if points is not None:
        for a in list(g):
            g.remove(a)
        arr = ET.SubElement(g, "Array", {"as": "points"})
        for x, y in points:
            ET.SubElement(arr, "mxPoint", {"x": str(x), "y": str(y)})
    p.drawio.write_text(ET.tostring(root, encoding="unicode"))


def _generate(p: Paths, tidy: bool = False) -> list[str]:
    log: list[str] = []
    run_generate(p.yaml, p.base / "gen", log.append, tidy=tidy)
    return log


def test_wire_drawn_backwards_is_turned(p: Paths) -> None:
    y = p.yaml.read_text()
    _edit(p, "wire:u_mux.sel", swap=True, points=[(900, 100), (950, 300)])
    assert "update: vpipe_top.drawio: turned 1 wire round" in _generate(p)
    c = _cells(p)["wire:u_mux.sel"]
    assert (c.source, c.target) == ("pin:u_sel_reg.q", "pin:u_mux.sel")
    assert (c.style["exitX"], c.style["entryX"]) == ("1", "0")
    assert c.style["endArrow"] == "block" and c.style["startArrow"] == "none"
    assert c.points == [(950, 300), (900, 100)]
    assert p.yaml.read_text() == y
    assert not [m for m in _generate(p) if m.startswith("update:")]


def test_inverted_wire_drawn_backwards(p: Paths) -> None:
    _edit(p, "wire:u_mux.sel", swap=True, style="startArrow=oval;")  # the bubble is at the input
    _generate(p)
    assert _cells(p)["wire:u_mux.sel"].style["endArrow"] == "oval"
    assert "sel: ~u_sel_reg.q" in p.yaml.read_text()


def test_wrong_wires_are_not_turned(p: Paths) -> None:
    _edit(p, "wire:u_mux.sel", swap=True)
    text = p.drawio.read_text().replace('target="pin:u_sel_reg.q"', 'target="pin:u_sel_reg.d"')
    p.drawio.write_text(text)
    assert main(["generate", str(p.yaml), "-o", str(p.base / "gen")]) == 1
    assert _cells(p)["wire:u_mux.sel"].target == "pin:u_sel_reg.d"


def test_new_ports_inputs_first(tmp_path: Path) -> None:
    assert main(["new", str(tmp_path / "t"), "--no-open"]) == 0
    p = Paths.for_design(tmp_path / "t.yaml")

    def port(name: str, d: str, y: int) -> str:
        return (f'<object id="p{name}" label="%name%" placeholders="1" grtl="port" name="{name}" dir="{d}" type="">'
                f'<mxCell style="shape=step;" vertex="1" parent="1"><mxGeometry x="{0 if d == "input" else 500}" '
                f'y="{y}" width="60" height="16" as="geometry"/></mxCell></object>')

    def wire(a: str, b: str) -> str:
        return (f'<mxCell id="w{b}" edge="1" parent="1" style="" source="p{a}" target="p{b}">'
                '<mxGeometry relative="1" as="geometry"/></mxCell>')

    cells = (port("b", "input", 300) + port("y", "output", 0) + port("a", "input", 100) + port("z", "output", 200)
             + wire("b", "y") + wire("a", "z"))
    p.drawio.write_text(p.drawio.read_text().replace("</root>", cells.replace('type=""', 'type="logic"') + "</root>"))
    run_generate(p.yaml, tmp_path / "gen", _quiet)
    sv = (tmp_path / "gen" / "t.sv").read_text()
    assert re.findall(r"^  (?:input|output)\s+logic (\w+)", sv, re.M) == ["a", "b", "y", "z"]
    # What the YAML has keeps its place, wherever it is drawn.
    _edit(p, "pa", y=900)
    run_generate(p.yaml, tmp_path / "gen", _quiet)
    assert (tmp_path / "gen" / "t.sv").read_text() == sv


def test_gates_are_renamed_by_typing(tmp_path: Path) -> None:
    assert main(["new", str(tmp_path / "t"), "--no-open"]) == 0
    p = Paths.for_design(tmp_path / "t.yaml")
    p.yaml.write_text("top: t\nports:\n  a: {dir: input}\n  y: {dir: output, from: u_not.y}\nnodes:\n  u_not:\n"
                      "    kind: logic\n    module: grtl_not\n    connect: {a: a}\n")
    run_generate(p.yaml, tmp_path / "gen", _quiet)
    e = _cells(p)["node:u_not"]
    assert e.elem.get("placeholder") == "instance" and e.style.get("editable") == "1"
    p.drawio.write_text(p.drawio.read_text().replace('instance="u_not"', 'instance="u_inv&lt;br&gt;"'))
    run_generate(p.yaml, tmp_path / "gen", _quiet)
    assert "grtl_not u_inv (" in (tmp_path / "gen" / "t.sv").read_text()
    assert sync(p, _quiet) == "none"


def test_arrow_ends_at_the_edge_of_an_output_port(p: Paths) -> None:
    wires = [c for c in _cells(p).values() if c.edge and (c.target or "").startswith("port:")]
    assert wires and all(c.style["entryPerimeter"] == "0" for c in wires)


def test_generate_tidy(p: Paths) -> None:
    before = _cells(p)["wire:u_bright.s_axis_tdata"].points
    box = _cells(p)["node:u_bright"].box
    assert box is not None
    _edit(p, "node:u_bright", y=box.y + 400)
    _generate(p)
    assert _cells(p)["wire:u_bright.s_axis_tdata"].points == before  # draw.io's own
    assert "export: vpipe_top.yaml -> vpipe_top.drawio" in _generate(p, tidy=True)
    after, moved = _cells(p)["wire:u_bright.s_axis_tdata"], _cells(p)["node:u_bright"].box
    assert after.points != before and moved is not None and moved.y == box.y + 400
    assert sync(p, _quiet) == "none"


def test_generate_tidy_keeps_bends_drawn_by_hand(p: Paths) -> None:
    _edit(p, "wire:u_mux.sel", points=[(900, -300), (950, -300)])
    _generate(p, tidy=True)
    assert _cells(p)["wire:u_mux.sel"].points == [(900, -300), (950, -300)]


@verilator
def test_make_sim_fails_when_the_testbench_does(p: Paths) -> None:
    shutil.copy(ROOT / "examples" / "vpipe" / "Makefile", p.base / "Makefile")
    sv = p.base / "gen" / "vpipe_top.sv"
    assert subprocess.run(["make", "-C", str(p.base), "sim", f"TOP_SV={sv}"], capture_output=True).returncode == 0
    sv.write_text(re.sub(r"(\.sel +\()(u_sel_reg__q)", r"\1~\2", sv.read_text()))
    r = subprocess.run(["make", "-C", str(p.base), "sim", f"TOP_SV={sv}"], capture_output=True, text=True)
    assert r.returncode != 0 and "FAIL" in r.stdout

"""draw.io's own logic gates are drawings; whoever takes them for parts is told."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from graphical_rtl.drawio import page_model, read_cells, read_pages
from graphical_rtl.standard import standard_hint
from graphical_rtl.sync import Paths, SyncError, run_generate

LG = "shape=mxgraph.electrical.logic_gates."


def _quiet(_m: str) -> None:
    pass


@pytest.fixture()
def p(workdir: Path) -> Paths:
    paths = Paths.for_design(workdir / "vpipe_top.yaml")
    run_generate(paths.yaml, workdir / "gen", _quiet)
    return paths


def _gate(style: str) -> str:
    return (f'<mxCell id="g" value="" style="{style}" vertex="1" parent="1">'
            '<mxGeometry x="0" y="2000" width="100" height="60" as="geometry"/></mxCell>')


def _add(p: Paths, *cells: str) -> None:
    p.drawio.write_text(p.drawio.read_text().replace("</root>", "".join(cells) + "</root>"))


@pytest.mark.parametrize("style,use", [
    ("logic_gate;operation=and;", "grtl_and of"), ("logic_gate;operation=or;", "grtl_or of"),
    ("logic_gate;operation=xor;", "grtl_xor of"), ("logic_gate;operation=and;negating=1;", "grtl_nand of"),
    ("logic_gate;operation=or;negating=1;", "grtl_nor of"), ("logic_gate;operation=xor;negating=1;", "grtl_xnor of"),
    ("inverter_2;", "grtl_not of"), ("d_type_flip-flop;", "grtl_dff of"), ("jk_flip-flop;", "a part of"),
])
def test_wired_gate_says_what_to_use(p: Paths, style: str, use: str) -> None:
    _add(p, _gate(LG + style), '<mxCell id="w" edge="1" parent="1" style="" source="pin:u_sel_reg.q" target="g">'
         '<mxGeometry relative="1" as="geometry"/></mxCell>')
    before = p.drawio.read_text()
    with pytest.raises(SyncError, match=f"is only a drawing: use {use} 'graphical-rtl' in the shape panel") as ei:
        run_generate(p.yaml, p.base / "gen", _quiet)
    assert "[cell: w, g]" in str(ei.value)
    assert p.drawio.read_text() == before


def test_gate_that_is_not_wired_is_a_decoration(p: Paths) -> None:
    _add(p, _gate(LG + "logic_gate;operation=and;"))
    log: list[str] = []
    run_generate(p.yaml, p.base / "gen", log.append)
    assert not [m for m in log if m.startswith("warning:")] and "mxgraph.electrical" in p.layout.read_text()


def test_our_gates_and_other_shapes_have_no_hint(p: Paths) -> None:
    _add(p, _gate("shape=mxgraph.electrical.resistors.resistor_1;"))
    assert not [c.id for c in read_cells(page_model(read_pages(p.drawio.read_text())[0])) if standard_hint(c)]
    assert standard_hint(None) == ""
    assert ET.fromstring(p.drawio.read_text()) is not None


def test_title_box_does_not_take_wires(p: Paths) -> None:
    cells = {c.id: c for c in read_cells(page_model(read_pages(p.drawio.read_text())[0]))}
    assert cells["grtl:design"].style["connectable"] == "0"

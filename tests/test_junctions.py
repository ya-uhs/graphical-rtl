"""Crossing or connected: arcs, dots, and junctions drawn by hand."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from graphical_rtl.cli import main
from graphical_rtl.drawio import STYLE, Cell, page_model, read_cells, read_pages
from graphical_rtl.junctions import branch_points
from graphical_rtl.sync import Paths, SyncError, run_check, run_generate, sync


def _quiet(_m: str) -> None:
    pass


@pytest.mark.parametrize("paths,expect", [
    ([[(0, 0), (10, 0)], [(0, 0), (5, 0), (5, 9)]], [(5, 0)]),  # a T
    ([[(0, 0), (10, 0)], [(0, 0), (10, 0)]], []),  # the same way
    ([[(0, 0), (5, 0), (5, 9)], [(0, 0), (5, 0), (5, -9)]], [(5, 0)]),  # up and down
    ([[(0, 0), (5, 0), (5, 9)]], []),  # a bend
    ([[(0, 0), (5, 0), (5, 9)], [(0, 0), (8, 0), (8, 9)], [(0, 0), (20, 0)]], [(5, 0), (8, 0)]),
    ([[(0, 0), (10, 0)], [(5, -5), (5, 0), (5, 5)]], [(5, 0)]),  # a cross with a corner on it
    ([[(0, 0), (4, 0)], [(6, 0), (9, 0)]], []),
])
def test_branch_points(paths: list[list[tuple[float, float]]], expect: list[tuple[float, float]]) -> None:
    assert branch_points(paths) == expect


@pytest.fixture()
def p(workdir: Path) -> Paths:
    paths = Paths.for_design(workdir / "vpipe_top.yaml")
    run_generate(paths.yaml, workdir / "gen", _quiet)
    return paths


def _generate(p: Paths) -> list[str]:
    log: list[str] = []
    run_generate(p.yaml, p.base / "gen", log.append)
    return log


def _cells(p: Paths) -> dict[str, Cell]:
    return {c.id: c for c in read_cells(page_model(read_pages(p.drawio.read_text())[0]))}


def _dots(p: Paths) -> dict[str, set[str]]:
    """net's wires -> its dots"""
    out: dict[str, set[str]] = {}
    for c in _cells(p).values():
        if c.grtl == "dot":
            out.setdefault(c.attrs["wires"], set()).add(c.id)
    return out


def _rule(p: Paths, text: str) -> None:
    y = p.layout.read_text()
    k = text.split(":")[0]
    p.layout.write_text(re.sub(rf"  {k}: .*", f"  {text}", y, count=1))
    run_generate(p.yaml, p.base / "gen", _quiet)


def test_dots_are_on_the_wires_of_their_net(p: Paths) -> None:
    cells = _cells(p)
    dots = [c for c in cells.values() if c.grtl == "dot"]
    assert any("wire:u_tpg.clk" in c.attrs["wires"] for c in dots)
    for c in dots:
        wires = [cells[w] for w in c.attrs["wires"].split()]
        assert len(wires) > 1 and len({w.source for w in wires}) == 1
        assert c.box is not None
        x, y = c.box.x + 4, c.box.y + 4
        ys = {q[1] for w in wires for q in w.points}
        xs = {q[0] for w in wires for q in w.points}
        assert x in xs or y in ys


def test_no_dot_where_nets_only_cross(p: Paths) -> None:
    for wires in _dots(p):
        ids = wires.split()
        assert len({_cells(p)[w].source for w in ids}) == 1


def test_arcs_and_dots_can_be_turned_off(p: Paths) -> None:
    assert all(c.style.get("jumpStyle") == "arc" for c in _cells(p).values() if c.id.startswith("wire:"))
    _rule(p, "jumps: false")
    assert _dots(p) and not any("jumpStyle" in c.style for c in _cells(p).values())
    _rule(p, "dots: false")
    assert not _dots(p)


def test_dots_mean_nothing(p: Paths) -> None:
    y, lay = p.yaml.read_text(), p.layout.read_text()
    assert main(["import", str(p.drawio)]) == 0
    assert (p.yaml.read_text(), p.layout.read_text()) == (y, lay)
    run_check(p.yaml, p.base / "gen", _quiet)
    p.drawio.write_text(re.sub(r'<object id="dot:.*?</object>', "", p.drawio.read_text(), flags=re.S))
    assert sync(p, _quiet) == "import"
    assert (p.yaml.read_text(), p.layout.read_text()) == (y, lay)


def test_dots_take_the_colour_of_the_net(p: Paths) -> None:
    _rule(p, "colors: {clk: '#e07000'}")
    cells = _cells(p)
    clk = [c for c in cells.values() if c.grtl == "dot" and "wire:u_tpg.clk" in c.attrs["wires"].split()]
    assert clk and all(c.style["fillColor"] == "#e07000" for c in clk)


def _change(p: Paths, cid: str, dy: float) -> None:
    root = ET.fromstring(p.drawio.read_text())
    e = next(x for x in root.iter() if x.get("id") == cid)
    g = e.find("mxCell/mxGeometry")
    assert g is not None
    g.set("y", f"{float(g.get('y', '0')) + dy:g}")
    p.drawio.write_text(ET.tostring(root, encoding="unicode"))


def test_dots_that_no_longer_fit_are_taken_away(p: Paths) -> None:
    before = _dots(p)
    _change(p, "node:u_oreg", 300)
    log = _generate(p)
    assert "update: vpipe_top.drawio: took away branch dots that no longer fit the wires" in log
    after = _dots(p)
    assert after == {w: d for w, d in before.items() if "u_oreg." not in w}
    assert len(after) < len(before)
    assert not [m for m in _generate(p) if m.startswith("update:")]
    run_generate(p.yaml, p.base / "gen", _quiet, tidy=True)
    assert any("u_oreg." in w for w in _dots(p))  # back, in the right place


def test_dots_stay_when_something_else_changes(p: Paths) -> None:
    before = _dots(p)
    root = ET.fromstring(p.drawio.read_text())
    e = next(x for x in root.iter() if x.get("id") == "wire:u_mux.sel")
    e.set("style", e.get("style", "") + "endArrow=oval;")
    p.drawio.write_text(ET.tostring(root, encoding="unicode"))
    _generate(p)
    assert _dots(p) == before


# -- junctions drawn by hand -------------------------------------------------------------


def _junction(cid: str) -> str:
    return (f'<mxCell id="{cid}" value="" style="{STYLE["junction"]}" vertex="1" parent="1">'
            '<mxGeometry x="100" y="900" width="20" height="20" as="geometry"/></mxCell>')


def _wire(cid: str, a: str, b: str, style: str = "") -> str:
    ends = (f' source="{a}"' if a else "") + (f' target="{b}"' if b else "")
    return (f'<mxCell id="{cid}" edge="1" parent="1" style="{style}"{ends}><mxGeometry relative="1" as="geometry">'
            '<Array as="points"><mxPoint x="5" y="5"/></Array></mxGeometry></mxCell>')


def _redraw(p: Paths, *drop: str, add: str = "") -> None:
    text = p.drawio.read_text()
    for w in drop:
        text, n = re.subn(rf'<mxCell id="{re.escape(w)}".*?</mxCell>', "", text, flags=re.S)
        assert n == 1, w
    p.drawio.write_text(text.replace("</root>", add + "</root>"))


CLK = ("wire:u_bright.clk", "wire:u_oreg.clk")


def test_junction(p: Paths) -> None:
    y = p.yaml.read_text()
    _redraw(p, *CLK, add=_junction("j") + _wire("a", "port:clk", "j") + _wire("b", "j", "pin:u_bright.clk")
            + _wire("c", "j", "pin:u_oreg.clk"))
    assert [m for m in _generate(p) if m.startswith("import")]
    assert p.yaml.read_text() == y and "u_bright.clk" not in p.layout.read_text()  # no bends of half a wire
    assert "waypoint" not in p.layout.read_text()  # nor a decoration
    run_check(p.yaml, p.base / "gen", _quiet)
    assert main(["export", str(p.yaml)]) == 0
    assert "waypoint" not in p.drawio.read_text()  # drawn as two wires and a dot
    assert any({*CLK} <= set(w.split()) for w in _dots(p))


def test_chain_of_junctions_any_way_round(p: Paths) -> None:
    y = p.yaml.read_text()
    _redraw(p, *CLK, add=_junction("j") + _junction("k") + _wire("a", "j", "port:clk") + _wire("m", "k", "j")
            + _wire("b", "pin:u_bright.clk", "j") + _wire("c", "k", "pin:u_oreg.clk"))
    _generate(p)
    assert p.yaml.read_text() == y


def test_junction_with_an_inverted_branch(p: Paths) -> None:
    _redraw(p, "wire:u_mux.sel", add=_junction("j") + _wire("a", "pin:u_sel_reg.q", "j")
            + _wire("b", "j", "pin:u_mux.sel", "endArrow=oval;"))
    _generate(p)
    assert "sel: ~u_sel_reg.q" in p.yaml.read_text()


def test_constant_on_a_junction_is_copied(p: Paths) -> None:
    const = ('<object id="k1" label="%value%" placeholders="1" grtl="const" value="1\'b1"><mxCell style="" vertex="1" '
             'parent="1"><mxGeometry x="0" y="0" width="40" height="16" as="geometry"/></mxCell></object>')
    _redraw(p, "wire:u_sel_and.a", "wire:u_sel_and.b", "wire:u_tpg.enable",
            add=const + _junction("j") + _wire("a", "k1", "j") + _wire("b", "j", "pin:u_sel_and.a")
            + _wire("c", "port:cfg_use_tpg", "pin:u_sel_and.b") + _wire("d", "port:cfg_tpg_en", "pin:u_tpg.enable"))
    _generate(p)
    assert "a: 1'b1" in p.yaml.read_text()


@pytest.mark.parametrize("add,expect", [
    (_wire("a", "port:clk", "j") + _wire("b", "j", "pin:u_bright.clk") + _wire("c", "pin:u_sel_reg.q", "j"),
     "a junction needs one driver, not 2"),
    (_wire("b", "j", "pin:u_bright.clk"), "a junction needs one driver: it has none"),
    (_wire("a", "port:clk", "j"), "a junction that drives nothing"),
    (_wire("a", "port:clk", "j") + _wire("b", "j", ""), "floating wire: one end is not attached"),
    (_wire("a", "port:clk", "j") + _wire("b", "j", "node:u_bright"), "attached to the body of 'u_bright'"),
    (_wire("a", "port:clk", "j", "endArrow=oval;") + _wire("b", "j", "pin:u_bright.clk"),
     "inversion bubble must be on the input"),
])
def test_junctions_that_make_no_sense(p: Paths, add: str, expect: str) -> None:
    _redraw(p, "wire:u_bright.clk", add=_junction("j") + add)
    before = p.yaml.read_text()
    with pytest.raises(SyncError, match=expect):
        _generate(p)
    assert p.yaml.read_text() == before


def test_junction_next_to_the_circuit_is_a_drawing(p: Paths) -> None:
    _redraw(p, add=_junction("j") + _junction("k") + _wire("a", "j", "k"))
    log = _generate(p)
    assert len([m for m in log if m.startswith("warning:")]) == 1
    assert "waypoint" in p.layout.read_text()


def test_pin_driven_by_a_wire_and_a_junction(p: Paths) -> None:
    _redraw(p, add=_junction("j") + _wire("a", "port:clk", "j") + _wire("b", "j", "pin:u_bright.clk"))
    with pytest.raises(SyncError, match="u_bright.clk is driven by 2 wires"):
        _generate(p)

"""The project's own symbols (symbols.drawio): how its modules look, and nothing else."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from graphical_rtl.check import DesignError
from graphical_rtl.cli import main
from graphical_rtl.drawio import Cell, merge_style, page_model, read_cells, read_pages
from graphical_rtl.gates import Symbol
from graphical_rtl.svlib import SvError
from graphical_rtl.symbols import load_symbols, read_drawings, read_symbols
from graphical_rtl.sync import Paths, run_check, run_generate, sync
from graphical_rtl.tray import tray_members


def _quiet(_m: str) -> None:
    pass


@pytest.fixture()
def p(workdir: Path) -> Paths:
    paths = Paths.for_design(workdir / "vpipe_top.yaml")
    run_generate(paths.yaml, workdir / "gen", _quiet)
    assert main(["symbols", str(paths.yaml), "--no-open"]) == 0
    return paths


def _file(p: Paths) -> Path:
    return p.base / "symbols.drawio"


def _cells(path: Path) -> dict[str, Cell]:
    return {c.id: c for c in read_cells(page_model(read_pages(path.read_text())[0]))}


def _edit(path: Path, cid: str, style: str = "", label: str | None = None, **geometry: float) -> None:
    """Change a shape, as in draw.io."""
    root = ET.fromstring(path.read_text())
    e = next(x for x in root.iter() if x.get("id") == cid)
    m = e if e.tag == "mxCell" else e.find("mxCell")
    assert m is not None
    m.set("style", merge_style(m.get("style", ""), style))
    if label is not None:
        e.set("label", label)
    g = m.find("mxGeometry")
    assert g is not None
    for k, v in geometry.items():
        g.set(k, f"{v:g}")
    path.write_text(ET.tostring(root, encoding="unicode"))


def _draw(p: Paths) -> None:
    """bright_adj as an orange trapezoid, its output data pin further down."""
    f = _file(p)
    _edit(f, "symbol:bright_adj", "shape=trapezoid;perimeter=none;direction=south;fillColor=#ffe6cc;",
          label="<b>%instance%</b>", width=300, height=240)
    _edit(f, "symbol:bright_adj.m_axis_tdata", x=295, y=183)
    _edit(f, "symbol:bright_adj.clk", "noLabel=1;")


def _generate(p: Paths) -> list[str]:
    log: list[str] = []
    run_generate(p.yaml, p.base / "gen", log.append)
    return log


def _look(p: Paths, inst: str = "u_bright") -> tuple[str | None, float, float, str]:
    c = next(c for c in _cells(p.drawio).values() if c.attrs.get("instance") == inst)
    assert c.box is not None
    return c.style.get("shape"), c.box.w, c.box.h, c.style.get("fillColor", "")


PLAIN = (None, 230.0, 206.0, "#dae8fc")
DRAWN = ("trapezoid", 300.0, 240.0, "#ffe6cc")


def test_symbols_file_is_made(p: Paths) -> None:
    drawn, untouched = read_drawings(_file(p).read_text())
    assert read_symbols(_file(p).read_text()) == {} and set(drawn) == untouched == {
        "tpg", "axis_mux2", "axis_reg", "axis_stats", "bright_adj", "lg_and2", "lg_reg"}
    assert "symbols: symbols.drawio" in p.yaml.read_text()
    assert "# --- input select ---" in p.yaml.read_text()  # comments are kept
    for c in _cells(_file(p)).values():  # to be changed, unlike in a diagram
        assert not {"editable", "resizable", "movable", "deletable"} & (set(c.style) - {"resizable"})
    assert sync(p, _quiet) == "none"


def test_untouched_symbols_look_like_before(p: Paths, tmp_path: Path) -> None:
    assert _look(p) == PLAIN
    assert _look(p, "u_sel_and") == (None, 130.0, 86.0, "#fff2cc")
    _draw(p)
    _generate(p)
    assert set(read_symbols(_file(p).read_text())) == {"bright_adj"}
    assert _look(p, "u_sel_and") == (None, 130.0, 86.0, "#fff2cc")


def test_untouched_stays_untouched_when_ports_change(p: Paths) -> None:
    f = p.base / "rtl" / "stream" / "bright_adj.sv"
    f.write_text(re.sub(r"(input\s+logic\s+rst_n,)", r"\1\n  input  logic gain,", f.read_text(), count=1))
    y = p.yaml.read_text()
    p.yaml.write_text(y.replace("      offset: cfg_offset\n", "      offset: cfg_offset\n      gain: cfg_tpg_en\n"))
    assert "update: symbols.drawio: u_bright_adj? (bright_adj): pins +gain" in _generate(p)
    assert read_symbols(_file(p).read_text()) == {}


def test_moved_symbol_is_still_untouched(p: Paths) -> None:
    _edit(_file(p), "symbol:tpg", x=3000, y=100)  # where it is in the file says nothing
    assert read_symbols(_file(p).read_text()) == {}


@pytest.mark.parametrize("change", [{"style": "fillColor=#ff0000;"}, {"label": "%instance%"}, {"width": 400}])
def test_any_change_counts(p: Paths, change: dict[str, str]) -> None:
    _edit(_file(p), "symbol:tpg", **change)  # pyright: ignore[reportArgumentType]
    assert set(read_symbols(_file(p).read_text())) == {"tpg"}


def test_symbol_is_used_and_kept(p: Paths) -> None:
    sv = (p.base / "gen" / "vpipe_top.sv").read_text()
    y = p.yaml.read_text()
    _draw(p)
    assert "export: vpipe_top.yaml -> vpipe_top.drawio" in _generate(p)
    assert _look(p) == DRAWN
    cells = _cells(p.drawio)
    c = cells["pin:u_bright.m_axis_tdata"]
    assert c.box is not None and (c.box.x, c.box.y) == (295, 185)  # on the grid
    assert cells["pin:u_bright.clk"].style.get("noLabel") == "1"
    assert cells["node:u_bright"].label == "<b>%instance%</b>"
    assert cells["node:u_bright"].style["editable"] == "0"  # in a diagram it behaves like any block
    assert main(["export", str(p.yaml)]) == 0
    assert _look(p) == DRAWN
    assert main(["export", "--relayout", str(p.yaml)]) == 0
    assert _look(p) == DRAWN
    assert main(["import", str(p.drawio)]) == 0
    assert p.yaml.read_text() == y and (p.base / "gen" / "vpipe_top.sv").read_text() == sv
    _generate(p)
    run_check(p.yaml, p.base / "gen", _quiet)


def test_wires_reach_the_pins(p: Paths) -> None:
    _draw(p)
    _generate(p)
    c = _cells(p.drawio)
    pin, node, sink = c["pin:u_bright.m_axis_tdata"].box, c["node:u_bright"].box, c["wire:u_oreg.s_axis_tdata"]
    assert pin is not None and node is not None and sink.source == "pin:u_bright.m_axis_tdata"
    assert sink.points[0][1] == node.y + pin.y + 5  # leaves at the height of the pin


def test_tray_has_it_too(p: Paths) -> None:
    _draw(p)
    _generate(p)
    cells = read_cells(page_model(read_pages(p.drawio.read_text())[0]))
    inside = tray_members(cells)
    c = next(c for c in cells if c.id in inside and c.attrs.get("module") == "bright_adj")
    assert c.style["shape"] == "trapezoid" and c.box is not None and c.box.w == 300
    assert not [m for m in _generate(p) if m.startswith("update:")]


def test_drawing_that_is_not_converted_is_kept(p: Paths, monkeypatch: pytest.MonkeyPatch,
                                               capsys: pytest.CaptureFixture[str]) -> None:
    def fake(_d: Path) -> bool:
        return True

    monkeypatch.setattr("graphical_rtl.cli.open_diagram", fake)
    _draw(p)
    p.drawio.write_text(re.sub(r'(id="wire:u_mux\.sel" style="[^"]*)"', r'\1endArrow=oval;"', p.drawio.read_text()))
    assert main(["open", str(p.yaml)]) == 0
    assert "not converted yet" in capsys.readouterr().out and _look(p) == PLAIN
    log = _generate(p)
    assert [m.split(":")[0] for m in log if m.startswith(("import", "export"))] == ["import", "export"]
    assert "~u_sel_reg.q" in p.yaml.read_text() and _look(p) == DRAWN
    assert sync(p, _quiet) == "none"


def test_open_shows_new_symbols(p: Paths, monkeypatch: pytest.MonkeyPatch) -> None:
    def fake(_d: Path) -> bool:
        return True

    monkeypatch.setattr("graphical_rtl.cli.open_diagram", fake)
    _draw(p)
    assert main(["open", str(p.yaml)]) == 0
    assert _look(p) == DRAWN


def test_symbol_of_a_module_that_is_not_used_changes_nothing(p: Paths) -> None:
    (p.base / "x.sv").write_text("module spare (input logic a, output logic y); assign y = a; endmodule\n")
    with (p.base / "vpipe.f").open("a") as f:
        f.write("\nx.sv\n")
    assert main(["symbols", str(p.yaml), "spare", "--no-open"]) == 0
    _generate(p)
    run_generate(p.yaml, p.base / "gen", _quiet)
    _edit(_file(p), "symbol:spare", "fillColor=#000000;")
    assert not [m for m in _generate(p) if m.startswith("export")]


def test_ports_of_the_module_change(p: Paths) -> None:
    _draw(p)
    _generate(p)
    f = p.base / "rtl" / "stream" / "bright_adj.sv"
    f.write_text(re.sub(r"(input\s+logic\s+rst_n,)", r"\1\n  input  logic gain,", f.read_text(), count=1))
    y = p.yaml.read_text()
    p.yaml.write_text(y.replace("      offset: cfg_offset\n", "      offset: cfg_offset\n      gain: cfg_tpg_en\n"))
    log = _generate(p)
    assert "update: symbols.drawio: u_bright_adj? (bright_adj): pins +gain" in log
    s = read_symbols(_file(p).read_text())["bright_adj"]
    assert "gain" in dict(s.rows) and (s.w, s.h) == (300, 240)
    c = _cells(p.drawio)["pin:u_bright.gain"]
    assert c.box is not None and c.box.y == dict(s.rows)["gain"]
    assert not [m for m in _generate(p) if m.startswith(("update", "export"))]


@pytest.mark.parametrize("style", ["shape=ellipse;", "fillColor=#ff0000;"])
def test_narrow_symbol_stays_narrow_when_ports_change(p: Paths, style: str) -> None:
    _edit(_file(p), "symbol:bright_adj", style, width=120)
    _generate(p)
    f = p.base / "rtl" / "stream" / "bright_adj.sv"
    f.write_text(re.sub(r"(input\s+logic\s+rst_n,)", r"\1\n  input  logic gain,", f.read_text(), count=1))
    with pytest.raises(DesignError, match="u_bright.gain: input is not connected"):
        _generate(p)  # the pin is there, to be wired
    s = read_symbols(_file(p).read_text())["bright_adj"]
    assert s.w == 120 and "gain" in dict(s.rows)
    assert _look(p)[1] == 120
    c = next(c for c in _cells(p.drawio).values() if c.attrs.get("port") == "gain" and c.parent == "node:u_bright")
    assert c.box is not None and c.box.x == -5
    out = next(c for c in _cells(p.drawio).values() if c.id == "pin:u_bright.m_axis_tdata")
    assert out.box is not None and out.box.x == 115


def test_added_later(p: Paths) -> None:
    _draw(p)
    before, _ = read_drawings(_file(p).read_text())
    assert main(["symbols", str(p.yaml), "grtl_and", "--no-open"]) == 0  # a built-in part, too
    after, untouched = read_drawings(_file(p).read_text())
    assert "grtl_and" in untouched and "bright_adj" not in untouched
    assert {k: v for k, v in after.items() if k != "grtl_and"} == before
    text = _file(p).read_text()
    assert main(["symbols", str(p.yaml), "--no-open"]) == 0
    assert _file(p).read_text() == text


def test_unknown_module(p: Paths, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["symbols", str(p.yaml), "axis_regs", "--no-open"]) == 1
    assert "no module 'axis_regs' (did you mean axis_reg or axis_stats?)" in capsys.readouterr().err


def test_not_over_edits_that_are_not_converted(p: Paths, capsys: pytest.CaptureFixture[str]) -> None:
    p.drawio.write_text(p.drawio.read_text() + " ")
    assert main(["symbols", str(p.yaml), "grtl_and", "--no-open"]) == 1
    assert "run `grtl generate" in capsys.readouterr().err
    assert "grtl_and" not in read_drawings(_file(p).read_text())[0]


def test_shared_by_two_designs(p: Paths) -> None:
    (p.base / "lib").mkdir()
    _draw(p)
    _file(p).rename(p.base / "lib" / "sym.drawio")
    p.yaml.write_text(p.yaml.read_text().replace("symbols: symbols.drawio", "symbols: lib/sym.drawio"))
    _generate(p)
    assert _look(p) == DRAWN
    q = Paths.for_design(p.base / "other.yaml")
    q.yaml.write_text("top: other\nfilelist: vpipe.f\nsymbols: lib/sym.drawio\nports:\n  a: {dir: input}\n"
                      "  y: {dir: output, from: u.y}\nnodes:\n  u:\n    kind: logic\n    module: lg_and2\n"
                      "    connect: {a: a, b: \"1'b1\"}\n")
    _edit(p.base / "lib" / "sym.drawio", "symbol:lg_and2", "shape=ellipse;")
    run_generate(q.yaml, p.base / "gen", _quiet)
    assert _look(q, "u")[0] == "ellipse"
    _generate(p)
    assert _look(p, "u_sel_and")[0] == "ellipse"


def test_taking_symbols_out_again(p: Paths) -> None:
    _draw(p)
    _generate(p)
    p.yaml.write_text(p.yaml.read_text().replace("symbols: symbols.drawio\n", ""))
    _generate(p)
    assert _look(p) == PLAIN


@pytest.mark.parametrize("cid,change,expect", [
    ("symbol:tpg", {"style": "rotation=90;"}, "tpg: a rotated shape cannot be a symbol"),
    ("symbol:tpg.clk", {"y": 900}, "tpg.clk: the pin is outside of the shape"),
    ("symbol:tpg.clk", {"y": 65}, "tpg: the pins clk and rst_n are at the same height"),
])
def test_drawings_that_cannot_be_used(p: Paths, capsys: pytest.CaptureFixture[str], cid: str,
                                      change: dict[str, str], expect: str) -> None:
    _edit(_file(p), cid, **change)  # pyright: ignore[reportArgumentType]
    before = p.drawio.read_text()
    assert main(["generate", str(p.yaml), "-o", str(p.base / "gen")]) == 1
    err = capsys.readouterr().err
    assert expect in err and cid in err
    assert p.drawio.read_text() == before


def test_drawn_twice_or_with_something_inside(p: Paths) -> None:
    text = _file(p).read_text()
    with pytest.raises(ValueError, match="'tpg' is drawn twice"):
        read_symbols(text.replace('module="axis_reg"', 'module="tpg"'))
    inside = ('<mxCell id="t" value="hi" style="text;" vertex="1" parent="symbol:tpg">'
              '<mxGeometry width="10" height="10" as="geometry"/></mxCell>')
    with pytest.raises(ValueError, match="only pins can be inside a symbol"):
        read_symbols(text.replace("</root>", inside + "</root>"))


def test_missing_file(p: Paths, capsys: pytest.CaptureFixture[str]) -> None:
    _file(p).unlink()
    assert main(["generate", str(p.yaml), "-o", str(p.base / "gen")]) == 1
    assert "cannot read the symbols file" in capsys.readouterr().err
    with pytest.raises(SvError):
        load_symbols(p.base, "symbols.drawio")
    assert load_symbols(p.base, "") == {}


def test_fit() -> None:
    s = Symbol("", 60, 40, (("a", 5), ("gone", 25), ("y", 15)))
    assert s.fit(["a"], ["y"]).rows == (("a", 5), ("y", 15)) and s.fit(["a"], ["y"]).h == 40
    f = s.fit(["a", "b", "c"], ["y", "z"])
    rows = dict(f.rows)
    assert (rows["a"], rows["y"]) == (5, 15)
    assert len({rows[x] for x in "abc"}) == 3 and len({rows[x] for x in "yz"}) == 2
    assert all((y + 5) % 10 == 0 and y + 10 <= f.h for y in rows.values())

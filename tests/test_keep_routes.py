"""Wires that still fit stay as they are drawn: an edit of the YAML draws only what it
changes, and does not take the time of drawing everything."""

from __future__ import annotations

import re
import shutil
from pathlib import Path

import pytest

from graphical_rtl import route
from graphical_rtl.cli import main
from graphical_rtl.drawio import Box, Cell, page_model, read_cells, read_pages
from graphical_rtl.route import Point, Router, Wire, route_all
from graphical_rtl.yamlio import load_layout

from .conftest import VPIPE

Routes = dict[str, list[Point]]


@pytest.fixture()
def y(tmp_path: Path) -> Path:
    dst = tmp_path / "vpipe"
    shutil.copytree(VPIPE, dst, ignore=shutil.ignore_patterns("build", ".*.sync.json", "*.drawio", "*.layout.yaml"))
    p = dst / "vpipe_top.yaml"
    _gen(p)
    return p


@pytest.fixture()
def routed(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The wires that were searched a way for."""
    out: list[str] = []
    orig = Router.route

    def spy(self: Router, w: Wire) -> list[Point] | None:
        if w.key not in out:
            out.append(w.key)
        return orig(self, w)

    monkeypatch.setattr(Router, "route", spy)
    return out


def _gen(p: Path, *opts: str) -> None:
    assert main(["generate", str(p), "-o", str(p.parent / "gen"), *opts]) == 0


def _cells(p: Path) -> dict[str, Cell]:
    return {c.id: c for c in read_cells(page_model(read_pages(p.with_suffix(".drawio").read_text())[0]))}


def _routes(p: Path) -> Routes:
    return {c.id[5:]: c.points for c in _cells(p).values() if c.id.startswith("wire:")}


def _edit(p: Path, old: str, new: str) -> None:
    s = p.read_text()
    assert s.count(old) == 1, (old, s.count(old))
    p.write_text(s.replace(old, new))


def _fresh(p: Path, tmp: Path) -> str:
    """The diagram that is drawn when there was none."""
    d = tmp / "fresh"
    shutil.copytree(p.parent, d, ignore=shutil.ignore_patterns("*.drawio", ".*.sync.json", "gen"))
    _gen(d / p.name)
    return (d / p.with_suffix(".drawio").name).read_text()


def _crossed_out(p: Path) -> list[str]:
    """Wires of different nets that lie on each other, and wires through blocks."""
    cells = _cells(p)

    def at(cid: str, right: bool) -> Point:
        c = cells[cid]
        assert c.box
        x, yy = c.box.x, c.box.y
        parent = cells.get(c.parent or "")
        if parent is not None and parent.box is not None and parent.vertex:
            x, yy = x + parent.box.x, yy + parent.box.y
        return (x + (c.box.w if right else 0), yy + c.box.h / 2)

    segs: list[tuple[str, str, Point, Point]] = []
    for c in cells.values():
        if c.id.startswith("wire:") and c.source and c.target:
            pts = [at(c.source, True), *c.points, at(c.target, False)]
            segs += [(c.source, c.id, a, b) for a, b in zip(pts, pts[1:])]
    out: list[str] = []
    for i, (n, w, a, b) in enumerate(segs):
        for m, v, c, d in segs[i + 1:]:
            if n == m:
                continue
            for k in (0, 1):
                if a[k] == b[k] == c[k] == d[k]:
                    lo, hi = max(min(a[1 - k], b[1 - k]), min(c[1 - k], d[1 - k])), min(max(a[1 - k], b[1 - k]), max(c[1 - k], d[1 - k]))
                    if lo < hi:
                        out.append(f"{w} on {v}")
    for n, w, a, b in segs:
        assert a[0] == b[0] or a[1] == b[1], (w, a, b)
        for c in cells.values():
            if c.id.startswith("node:") and c.box and c.parent == "1":
                x0, x1, y0, y1 = min(a[0], b[0]), max(a[0], b[0]), min(a[1], b[1]), max(a[1], b[1])
                if x1 > c.box.x + 5 and x0 < c.box.right - 5 and y1 > c.box.y and y0 < c.box.bottom:
                    out.append(f"{w} through {c.id}")
    return out


def test_a_parameter(y: Path, routed: list[str]) -> None:
    before = _routes(y)
    _edit(y, "H_ACTIVE: 16", "H_ACTIVE: 32")
    _gen(y)
    assert _routes(y) == before and routed == []


def test_what_stays_is_still_automatic(y: Path) -> None:
    """It is not mistaken for bends drawn by hand when the diagram is read."""
    _edit(y, "H_ACTIVE: 16", "H_ACTIVE: 32")
    _gen(y)
    assert main(["import", str(y.with_suffix(".drawio"))]) == 0
    assert load_layout(y.with_suffix(".layout.yaml")).wires == {}


def test_a_new_block(y: Path, routed: list[str]) -> None:
    before = _routes(y)
    _edit(y, "nodes:\n", "nodes:\n  u_x: {kind: logic, module: lg_and2, connect: {a: cfg_tpg_en, b: u_sel_reg.q}, "
                         "params: {W: 1}, unused: [y]}\n")
    _gen(y)
    after = _routes(y)
    assert {k: after[k] for k in before} == before
    assert sorted(routed) == ["u_x.a", "u_x.b"] and _crossed_out(y) == []


def test_another_driver(y: Path, routed: list[str]) -> None:
    before = _routes(y)
    _edit(y, "sel: u_sel_reg.q", 'sel: "~u_sel_reg.q"')
    _gen(y)
    assert _routes(y) == before and routed == []  # inverted: the same way
    _edit(y, 'sel: "~u_sel_reg.q"', "sel: cfg_tpg_en")
    _edit(y, "connect: {clk: clk, rst_n: rst_n, d: u_sel_and.y}", "unused: [q], connect: {clk: clk, rst_n: rst_n, "
          "d: u_sel_and.y}") if "connect: {clk: clk, rst_n: rst_n, d: u_sel_and.y}" in y.read_text() else _unused(y)
    _gen(y)
    assert routed == ["u_mux.sel"] and _crossed_out(y) == []


def _unused(p: Path) -> None:
    p.write_text(re.sub(r"(  u_sel_reg:\n)", r"\1    unused: [q]\n", p.read_text().replace("    unused: []\n", "")))


def test_a_wire_that_is_gone(y: Path, routed: list[str]) -> None:
    """The constant that is there instead is in the way of two wires."""
    before = _routes(y)
    _edit(y, "sel: u_sel_reg.q", "sel: \"1'b0\"")
    _unused(y)
    _gen(y)
    after = _routes(y)
    assert _crossed_out(y) == [] and "u_mux.sel" in routed and len(routed) <= 3
    assert {k: v for k, v in after.items() if k not in routed} == {k: v for k, v in before.items() if k not in routed}


def _move(p: Path, name: str, x: float, yy: float) -> None:
    lay = p.with_suffix(".layout.yaml")
    s = lay.read_text()
    new, n = re.subn(rf"(  {name}: )\{{x: [-\d.]+, y: [-\d.]+\}}", rf"\1{{x: {x}, y: {yy}}}", s)
    assert n == 1
    lay.write_text(new)


def test_a_block_that_moved(y: Path, routed: list[str]) -> None:
    before = _routes(y)
    at = load_layout(y.with_suffix(".layout.yaml")).nodes["u_stats"]
    _move(y, "u_stats", at.x + 60, at.y + 100)
    _gen(y)
    after = _routes(y)
    assert _crossed_out(y) == []
    own = {k for k in after if k.startswith("u_stats.") or "u_stats" in (_cells(y)[f"wire:{k}"].source or "")}
    assert own <= set(routed) and len(set(routed) - own) < len(set(after) - own) / 4
    assert {k: v for k, v in after.items() if k not in routed} == {k: v for k, v in before.items() if k not in routed}


def test_a_block_moved_onto_a_wire(y: Path, routed: list[str]) -> None:
    before = _routes(y)
    (x, yy) = before["u_mux.s1_axis_tdata"][0] if before["u_mux.s1_axis_tdata"] else (850, 320)
    _move(y, "u_sel_and", x - 60, yy - 40)
    _gen(y)
    assert _crossed_out(y) == []
    assert any(not k.startswith("u_sel_and") for k in routed)


def test_tidy_draws_everything(y: Path, tmp_path: Path) -> None:
    _edit(y, "nodes:\n", "nodes:\n  u_x: {kind: logic, module: lg_and2, connect: {a: cfg_tpg_en, b: u_sel_reg.q}, "
                         "params: {W: 1}, unused: [y]}\n")
    _gen(y)
    kept = y.with_suffix(".drawio").read_text()
    _gen(y, "--tidy")
    assert y.with_suffix(".drawio").read_text() == _fresh(y, tmp_path) != kept


@pytest.mark.parametrize("how", [["export"], ["export", "--relayout"]])
def test_export_draws_everything(y: Path, routed: list[str], how: list[str]) -> None:
    assert main([*how, str(y)]) == 0
    assert set(routed) == set(_routes(y)) - {"nothing"}


def test_tidy_together_with_an_edit(y: Path, routed: list[str]) -> None:
    _edit(y, "H_ACTIVE: 16", "H_ACTIVE: 32")
    _gen(y, "--tidy")
    assert set(routed) == set(_routes(y))


@pytest.mark.parametrize(("rule", "all_of_them"), [("bend_cost: 40", True), ("cross_cost: 120", True), ("dots: true", False)])
def test_rules_of_the_routing(y: Path, routed: list[str], rule: str, all_of_them: bool) -> None:
    key, _, value = rule.partition(": ")
    _edit(y.with_suffix(".layout.yaml"), rule, f"{key}: {'false' if value == 'true' else int(value) + 10}")
    _gen(y)
    assert (set(routed) == set(_routes(y))) is all_of_them and (routed == []) is not all_of_them


def test_a_text_gets_its_room(tmp_path: Path) -> None:
    (tmp_path / "low.sv").write_text("module g8 (input logic [7:0] d, output logic [7:0] q); assign q = d; endmodule\n")
    (tmp_path / "low.f").write_text("low.sv\n")
    p = tmp_path / "t.yaml"
    p.write_text("top: t\nfilelist: low.f\nports:\n  a: {dir: input}\n  z: {dir: output, from: u_2.q}\n"
                 "  w: {dir: output, from: u_3.q}\nnodes:\n  u_1: {kind: block, module: g8, connect: {d: a}}\n"
                 + "".join(f"  u_{i}: {{kind: block, module: g8, connect: {{d: u_1.q}}}}\n" for i in (2, 3)))
    _gen(p)
    before = _routes(p)
    _edit(p, "u_3: {kind: block, module: g8, connect: {d: u_1.q}}",
          'u_3: {kind: block, module: g8, connect: {d: "u_1.q[7:0]"}}')
    _gen(p)
    after = _routes(p)
    pin, node = _cells(p)["pin:u_3.d"].box, _cells(p)["node:u_3"].box
    assert pin and node and before["u_3.d"] and node.x + pin.x - before["u_3.d"][-1][0] < 45
    assert node.x + pin.x - after["u_3.d"][-1][0] >= 45
    assert {k: v for k, v in after.items() if k != "u_3.d"} == {k: v for k, v in before.items() if k != "u_3.d"}


def test_diagrams_that_cannot_be_read(y: Path) -> None:
    from graphical_rtl.export import earlier_routes
    from graphical_rtl.schema import LayoutRules
    ends = {"a": ("pin:b", "pin:c")}
    for text in ("", "x", "<mxfile/>", "<mxfile><diagram/></mxfile>", "<mxGraphModel><root/></mxGraphModel>"):
        assert earlier_routes(text, LayoutRules(), ends) == {}
    assert earlier_routes(y.with_suffix(".drawio").read_text(), LayoutRules(), ends) == {}


def test_bends_that_were_moved_by_hand_are_not_automatic(y: Path) -> None:
    from graphical_rtl.export import earlier_routes
    from graphical_rtl.schema import LayoutRules
    text = y.with_suffix(".drawio").read_text()
    cells = _cells(y)
    w = next(c for c in cells.values() if c.id.startswith("wire:") and c.points)
    ends = {w.id[5:]: (w.source or "", w.target or "")}
    assert earlier_routes(text, LayoutRules(), ends) == {w.id[5:]: w.points}
    x = f'<mxPoint x="{w.points[0][0]:g}"'
    i = text.index(f'id="{w.id}"')
    moved = text[:i] + text[i:].replace(x, f'<mxPoint x="{w.points[0][0] + 10:g}"', 1)
    assert earlier_routes(moved, LayoutRules(), ends) == {}
    assert earlier_routes(text, LayoutRules(), {w.id[5:]: ("port:other", w.target or "")}) == {}
    assert earlier_routes(text, LayoutRules(), {w.id[5:]: (w.source or "", "pin:other.x")}) == {}


# -- taking over a route ----------------------------------------------------------

W = Wire("k", "n", (0, 100), (300, 200))


@pytest.mark.parametrize(("points", "fine"), [
    ([(150, 100), (150, 200)], True),
    ([(50, 100), (50, 150), (200, 150), (200, 200)], True),
    ([], False),                                          # not straight
    ([(150, 100), (160, 200)], False),                    # aslant
    ([(153, 100), (153, 200)], False),                    # between the lines of the grid
    ([(150, 100), (150, 150.5), (200, 150.5), (200, 200)], False),
    ([(150, 100), (150, 100), (150, 200)], False),        # a bend that is none
    ([(10, 100), (10, 200)], False),                      # bends before it is clear of the driver
    ([(290, 100), (290, 200)], False),                    # ... and of the sink
    ([(0, 150), (150, 150), (150, 200)], False),          # out of the driver downwards
    ([(150, 100), (150, 250), (300, 250)], False),        # into the sink from below
    ([(-50, 100), (-50, 200)], False),                    # out of the driver backwards
    ([(350, 100), (350, 200)], False),                    # into the sink from behind
    ([(-50, 100), (-50, 50), (20, 50), (20, 200)], False),     # backwards, and then past the place in front of it
    ([(280, 100), (280, 250), (350, 250), (350, 200)], False),  # past the place in front of the sink, and round it
])
def test_is_it_a_way(points: list[Point], fine: bool) -> None:
    r = Router([], [W])
    assert r.adopt(W, points) is fine
    assert ("k" in r.paths) is fine


@pytest.mark.parametrize(("src", "dst"), [
    ((0, 100), (300, 200)), ((0, 200), (300, 100)), ((300, 100), (0, 200)), ((300, 200), (0, 100)), ((300, 100), (0, 100)),
])
def test_it_is_as_if_it_had_been_searched(src: Point, dst: Point) -> None:
    """Also upwards and backwards: the same points are taken, in the same directions."""
    w = Wire("k", "n", src, dst)
    a, b = Router([], [w]), Router([], [w])
    found = a.route(w)
    assert found and b.adopt(w, found)
    assert a.paths == b.paths and a.occ == b.occ


def test_straight() -> None:
    w = Wire("k", "n", (0, 100), (300, 100))
    assert Router([], [w]).adopt(w, [])


@pytest.mark.parametrize(("box", "fine"), [
    (Box(100, 120, 100, 40), False), (Box(160, 120, 100, 40), True), (Box(150, 120, 50, 40), True),
    (Box(-100, 60, 130, 80), True),   # the driver's own block, with its margin
    (Box(270, 160, 130, 80), True),   # the sink's
])
def test_shapes_in_the_way(box: Box, fine: bool) -> None:
    assert Router([box], [W]).adopt(W, [(150, 100), (150, 200)]) is fine


@pytest.mark.parametrize(("other", "fine"), [
    ([(150, 120), (150, 180)], False),              # along it
    ([(100, 150), (200, 150)], True),               # across it
    ([(100, 100), (140, 100)], False),
    ([(150, 50), (150, 100)], False),               # ends in its bend
    ([(150, 50), (150, 150), (200, 150)], False),
])
def test_wires_of_other_nets(other: list[Point], fine: bool) -> None:
    for net, ok in (("m", fine), ("n", True)):
        r = Router([], [W])
        r.occupy_polyline(net, other)
        assert r.adopt(W, [(150, 100), (150, 200)]) is ok


def test_the_way_into_another_pin_is_kept_free() -> None:
    other = Wire("o", "m", (0, 300), (160, 150))
    assert Router([], [W, other]).adopt(W, [(170, 100), (170, 200)])
    assert not Router([], [W, other]).adopt(W, [(50, 100), (50, 150), (200, 150), (200, 200)])


def test_what_was_taken_over_is_in_the_way_of_the_others() -> None:
    other = Wire("o", "m", (0, 150), (300, 250))
    alone = route_all([], [other])["o"]
    x = alone[0][0]
    out = route_all([], [W, other], earlier={"k": [(x, 100), (x, 200)]})
    assert out["k"] == [(x, 100), (x, 200)] and out["o"] != alone


def test_what_does_not_fit_is_searched_again() -> None:
    out = route_all([Box(100, 120, 100, 40)], [W], earlier={"k": [(150, 100), (150, 200)]})
    assert out["k"] and out["k"] != [(150, 100), (150, 200)]


def test_the_same_net_may_share(monkeypatch: pytest.MonkeyPatch) -> None:
    w2 = Wire("k2", "n", (0, 100), (300, 300))
    ways: Routes = {"k": [(150, 100), (150, 200)], "k2": [(150, 100), (150, 300)]}
    monkeypatch.setattr(route, "PASSES", 0)
    assert route_all([], [W, w2], earlier=ways) == ways


# -- when it takes long ------------------------------------------------------------


def _log(p: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], slow: float) -> str:
    monkeypatch.setattr("graphical_rtl.sync.SLOW", slow)
    monkeypatch.setattr("graphical_rtl.sync.MANY", 4)
    capsys.readouterr()
    assert main(["export", str(p)]) == 0
    return capsys.readouterr().out


def test_says_what_would_help(y: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    out = _log(y, monkeypatch, capsys, 0)
    assert re.search(r"note: drawing the wires took \d+ s \(only the first time, or with --tidy\); faster with labels "
                     r"instead of wires: net_labels: \[clk, rst_n\] in the rules of the layout file", out)


def test_not_what_is_done_already(y: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    _edit(y.with_suffix(".layout.yaml"), "net_labels: []", "net_labels: [clk, rst_n]")
    out = _log(y, monkeypatch, capsys, 0)
    assert "note: drawing the wires took" in out and "faster" not in out


def test_only_ports_can_be_labels(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                  capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / "low.sv").write_text("module g8 (input logic [7:0] d, output logic [7:0] q); assign q = d; endmodule\n")
    (tmp_path / "low.f").write_text("low.sv\n")
    p = tmp_path / "t.yaml"
    p.write_text("top: t\nfilelist: low.f\nports:\n  a: {dir: input}\n"
                 "nodes:\n  u_1: {kind: block, module: g8, connect: {d: a}}\n"
                 + "".join(f"  u_{i}: {{kind: block, module: g8, connect: {{d: u_1.q}}, unused: [q]}}\n" for i in range(2, 7)))
    _gen(p)
    out = _log(p, monkeypatch, capsys, 0)
    assert "note: drawing the wires took" in out and "faster" not in out


def test_says_nothing_when_it_is_quick(y: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    assert "note:" not in _log(y, monkeypatch, capsys, 1000)


# -- where new blocks go -------------------------------------------------------------


def _overlaps(p: Path, margin: float = 0) -> list[tuple[str, str]]:
    boxes = [(c.id, c.box) for c in _cells(p).values() if c.id.startswith("node:") and c.box]
    return [(a, b) for i, (a, x) in enumerate(boxes) for b, z in boxes[i + 1:]
            if x.x < z.right + margin and z.x < x.right + margin and x.y < z.bottom + margin and z.y < x.bottom + margin]


def test_new_blocks_are_not_put_on_others(y: Path) -> None:
    """Next to the blocks they are wired to there may be one already."""
    before = {c.id: c.box for c in _cells(y).values() if c.id.startswith("node:")}
    new = "".join(f"  u_x{i}: {{kind: logic, module: lg_and2, params: {{W: 1}}, connect: {{a: {a}, b: u_sel_reg.q}}, "
                  f"unused: [{'' if i == 0 else 'y'}]}}\n" for i, a in enumerate(("cfg_tpg_en", "u_x0.y", "u_x0.y")))
    _edit(y, "nodes:\n", "nodes:\n" + new)
    _gen(y)
    assert _overlaps(y, 40) == [] and _crossed_out(y) == []
    assert {k: c.box for k, c in _cells(y).items() if k in before} == before


def test_the_first_layout_is_what_it_was(y: Path) -> None:
    """Only what is there already is kept clear of."""
    assert [(c.id, c.box.x, c.box.y) for c in _cells(y).values() if c.id.startswith("node:") and c.box][:3] == [
        ("node:u_sel_and", 300, 120), ("node:u_sel_reg", 830, 80), ("node:u_tpg", 300, 290)]

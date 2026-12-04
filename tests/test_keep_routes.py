"""Wires that still fit stay as they are drawn: an edit of the YAML draws only what it
changes, and does not take the time of drawing everything."""

from __future__ import annotations

import shutil
from itertools import pairwise
from pathlib import Path

import pytest

from graphical_rtl.cli import main
from graphical_rtl.drawio import Box, Cell, page_model, read_cells, read_pages
from graphical_rtl.route import Point, Router, Wire, route_all

from .conftest import VPIPE


@pytest.fixture()
def y(tmp_path: Path) -> Path:
    dst = tmp_path / "vpipe"
    shutil.copytree(VPIPE, dst, ignore=shutil.ignore_patterns("build", ".*.sync.json", "*.drawio", "*.layout.yaml"))
    p = dst / "vpipe_top.yaml"
    _gen(p)
    return p


def _gen(p: Path, *opts: str) -> None:
    assert main(["generate", str(p), "-o", str(p.parent / "gen"), *opts]) == 0


def _cells(p: Path) -> dict[str, Cell]:
    return {c.id: c for c in read_cells(page_model(read_pages(p.with_suffix(".drawio").read_text())[0]))}


def _edit(p: Path, old: str, new: str) -> None:
    s = p.read_text(encoding="utf-8")
    assert s.count(old) == 1, (old, s.count(old))
    p.write_text(s.replace(old, new), encoding="utf-8")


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
            segs += [(c.source, c.id, a, b) for a, b in pairwise(pts)]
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


def test_what_does_not_fit_is_searched_again() -> None:
    out = route_all([Box(100, 120, 100, 40)], [W], earlier={"k": [(150, 100), (150, 200)]})
    assert out["k"] and out["k"] != [(150, 100), (150, 200)]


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

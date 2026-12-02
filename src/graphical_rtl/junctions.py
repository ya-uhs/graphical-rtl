"""Dots where a net branches, as opposed to wires of different nets that only cross.

The dots follow from how the wires run. They are put there by export and mean nothing:
when a wire they belong to is changed in draw.io they are taken away (`drop_stale`)
rather than left in a wrong place; the next export puts them back.
"""

from __future__ import annotations

import hashlib
import xml.etree.ElementTree as ET
from collections.abc import Iterable
from itertools import pairwise

from .drawio import LOCK, Box, Cell, add_object, merge_style, read_cells

Point = tuple[float, float]
SIZE = 8
SIG_ATTR = "grtl_sig"
_STYLE = "ellipse;html=1;fillColor=#000000;strokeColor=none;connectable=0;movable=0;pointerEvents=0;" + LOCK


def branch_points(paths: list[list[Point]]) -> list[Point]:
    """Where three or more directions of the paths of one net meet."""
    segs: list[tuple[Point, Point]] = []
    for p in paths:
        segs += [(a, b) for a, b in pairwise(p) if a != b]
    out: list[Point] = []
    for v in sorted({p for path in paths for p in path}):
        x, y = v
        ways: set[str] = set()
        for (x1, y1), (x2, y2) in segs:
            if y1 == y2 == y and min(x1, x2) <= x <= max(x1, x2):
                ways |= {"left"} if min(x1, x2) < x else set()
                ways |= {"right"} if max(x1, x2) > x else set()
            elif x1 == x2 == x and min(y1, y2) <= y <= max(y1, y2):
                ways |= {"up"} if min(y1, y2) < y else set()
                ways |= {"down"} if max(y1, y2) > y else set()
        if len(ways) > 2:
            out.append(v)
    return out


def add_dots(root: ET.Element, model: ET.Element, nets: dict[str, list[tuple[str, list[Point]]]],
             colors: dict[str, str | None]) -> None:
    """Draw the dots of each net: its wires are (cell id, path)."""
    todo: list[tuple[ET.Element, list[str]]] = []
    n = 0
    for net, wires in nets.items():
        if len(wires) < 2:
            continue
        ids = [w for w, _ in wires]
        color = colors.get(net)
        style = merge_style(_STYLE, f"fillColor={color};") if color else _STYLE
        for x, y in branch_points([p for _, p in wires]):
            n += 1
            o = add_object(root, f"dot:{n}", "", {"grtl": "dot", "wires": " ".join(ids)}, style, "1",
                           Box(x - SIZE / 2, y - SIZE / 2, SIZE, SIZE))
            todo.append((o, ids))
    cells = {c.id: c for c in read_cells(model)}
    sigs: dict[tuple[str, ...], str] = {}
    for o, ids in todo:
        key = tuple(ids)
        if key not in sigs:
            sigs[key] = signature(cells, ids)
        o.set(SIG_ATTR, sigs[key])


def signature(cells: dict[str, Cell], wires: Iterable[str]) -> str:
    """How these wires run ("" if one of them is gone)."""
    parts: list[object] = []
    for w in wires:
        c = cells.get(w)
        if c is None or not c.edge:
            return ""
        parts += [w, c.source, c.target, [(round(x), round(y)) for x, y in c.points]]
        for end in (c.source, c.target):
            x = y = 0.0
            e = cells.get(end or "")
            while e is not None and e.box is not None:
                x, y = x + e.box.x, y + e.box.y
                e = cells.get(e.parent or "")
            parts.append((round(x), round(y)))
    return hashlib.sha1(repr(parts).encode()).hexdigest()[:12]


def drop_stale(cells: ET.Element, read: list[Cell]) -> None:
    """Take away the dots of nets whose wires have changed."""
    by_id = {c.id: c for c in read}
    sigs: dict[str, str] = {}
    for c in read:
        if c.grtl != "dot":
            continue
        wires = c.attrs.get("wires", "")
        if wires not in sigs:
            sigs[wires] = signature(by_id, wires.split())
        if c.attrs.get(SIG_ATTR) != sigs[wires]:
            cells.remove(c.elem)

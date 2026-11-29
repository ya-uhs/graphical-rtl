"""The parts tray: what can be drawn with, next to the diagram (on its own layer).

Copy a part out of it (Cmd/Ctrl + drag). Nothing in the tray is part of the circuit; it
is made again whenever the modules change or a part was dragged out without copying.
"""

from __future__ import annotations

import hashlib
import xml.etree.ElementTree as ET

from .drawio import Cell, add_object, Box, fmt
from .library import Part

TRAY_ID = "grtl:tray"
LAYER_ID = "grtl:parts"
SIG_ATTR = "grtl_parts"
WIDTH = 560
_TITLE = 30
_GAP = 20
_STYLE = (f"swimlane;startSize={_TITLE};html=1;collapsible=0;connectable=0;dropTarget=0;editable=0;deletable=0;"
          "fillColor=#f5f5f5;swimlaneFillColor=#fcfcfc;strokeColor=#bbbbbb;fontColor=#666666;fontStyle=0;")


def tray_members(cells: list[Cell]) -> set[str]:
    """Ids of the tray, its layer and everything in it."""
    inside = {c.id for c in cells if c.grtl == "tray"}
    for c in cells:  # parents come before their children
        if c.parent in inside:
            inside.add(c.id)
    return inside | {LAYER_ID}


def build_tray(parts: list[Part], x: float, y: float, prefix: str = "tray") -> list[ET.Element]:
    """The layer and the tray with its parts, as diagram cells (ids start with `prefix`)."""
    root = ET.Element("root")
    ET.SubElement(root, "mxCell", {"id": LAYER_ID, "value": "parts", "parent": "0"})
    tray = add_object(root, TRAY_ID, "parts: Cmd/Ctrl + drag to copy (not part of the circuit)",
                      {"grtl": "tray"}, _STYLE, LAYER_ID, Box(x, y, WIDTH, 0))
    px, py, row_h = float(_GAP), float(_TITLE + _GAP), 0.0
    for n, part in enumerate(parts):
        new_group = n > 0 and part.group != parts[n - 1].group
        if px > _GAP and (new_group or px + part.w > WIDTH - _GAP):
            px, py, row_h = float(_GAP), py + row_h + _GAP, 0.0
        _put(root, part, f"{prefix}:{n}", px, py)
        px += part.w + _GAP
        row_h = max(row_h, part.h + part.below)
    g = tray.find("mxCell/mxGeometry")
    assert g is not None
    g.set("height", fmt(py + row_h + _GAP))
    return list(root)


def _put(root: ET.Element, part: Part, prefix: str, x: float, y: float) -> None:
    model = part.model.find("root")
    assert model is not None
    ids: dict[str, str] = {}
    for e in list(model)[2:]:
        c = ET.fromstring(ET.tostring(e))
        ids[c.get("id", "")] = f"{prefix}:{len(ids)}"
        c.set("id", ids[c.get("id", "")])
        mx = c if c.tag == "mxCell" else c.find("mxCell")
        g = mx.find("mxGeometry") if mx is not None else None
        assert mx is not None and g is not None
        if mx.get("parent") in ids:
            mx.set("parent", ids[mx.get("parent", "")])
        else:
            mx.set("parent", TRAY_ID)
            g.set("x", fmt(x))
            g.set("y", fmt(y))
        root.append(c)


def signature(parts: list[Part]) -> str:
    h = hashlib.sha1()
    for p in parts:
        h.update(ET.tostring(p.model))
    return h.hexdigest()[:12]


def tray_place(read: list[Cell]) -> tuple[float, float] | None:
    return next(((c.box.x, c.box.y) for c in read if c.grtl == "tray" and c.box is not None), None)


def update_tray(cells: ET.Element, read: list[Cell], parts: list[Part] | None,
                place: tuple[float, float] | None = None) -> str:
    """Make the tray what it should be (None: no tray). A new one goes to `place`, or
    to the left of everything. Returns what was done, or ""."""
    tray = next((c for c in read if c.grtl == "tray"), None)
    inside = tray_members(read)
    if parts is None:
        if tray is None:
            return ""
    else:
        sig = signature(parts)
        n = sum(len(list(p.model.iter("mxCell"))) - 2 for p in parts)
        if tray is not None and tray.attrs.get(SIG_ATTR) == sig and len(inside) == n + 2:
            return ""
    shapes = [c for c in read if c.vertex and c.box is not None and c.id not in inside]
    at = tray_place(read) or place
    if at is not None:
        x, y = at
    else:
        tops = [c.box for c in shapes if c.box is not None and not any(c.parent == s.id for s in shapes)]
        x = min((b.x for b in tops), default=0) - WIDTH - 60
        y = min((b.y for b in tops), default=0)
    for c in read:
        if c.id in inside:
            if c.id == LAYER_ID and any(o.parent == LAYER_ID and o.id not in inside for o in read):
                continue  # something else was drawn on it
            cells.remove(c.elem)
    if parts is None:
        return "parts tray removed"
    # A part dragged out of the tray keeps its id: the new ones must differ.
    out, prefix, n = {c.id.partition(":")[0] for c in read if c.id not in inside}, "tray", 1
    while prefix in out:
        n += 1
        prefix = f"tray{n}"
    have_layer = any(e.get("id") == LAYER_ID for e in cells)
    for e in build_tray(parts, x, y, prefix):
        if e.get("id") == LAYER_ID and have_layer:
            continue
        if e.get("id") == TRAY_ID:
            e.set(SIG_ATTR, signature(parts))
        cells.append(e)
    return "parts tray updated" if tray is not None else "parts tray added"

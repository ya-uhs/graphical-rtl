"""Updating a diagram in place when the lower modules changed.

Only what follows from the modules is touched: the pins of each block. It works on
the .drawio file alone, so it also helps when the YAML does not fit the modules any
more (that is exactly when the new pins are needed to fix it) or when the diagram
has edits that are not converted yet.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET

from .drawio import (
    PIN,
    STYLE,
    Cell,
    add_object,
    Box,
    fmt,
    merge_style,
    node_size,
    page_model,
    pin_offset,
    read_cells,
    read_pages,
    split_list,
)
from .schema import NODE_KINDS
from .svlib import ModuleInfo, SvLibrary

# Attributes that are names: a stray newline typed in Edit Data breaks the label.
_NAMES = ("instance", "module", "name", "value", "top", "filelist")


def filelist_of(text: str) -> str | None:
    """The file list named on the diagram's title box."""
    pages = read_pages(text)
    for c in read_cells(page_model(pages[0])) if pages else []:
        if c.grtl == "design":
            return c.attrs.get("filelist", "").strip() or None
    return None


def refresh(text: str, lib: SvLibrary) -> tuple[str, list[str]]:
    """The diagram with its pins matching the modules, and what was changed."""
    root = ET.fromstring(text)
    pages = [root] if root.tag == "mxGraphModel" else list(root.findall("diagram"))
    if not pages:
        return text, []
    model = root if root.tag == "mxGraphModel" else page_model(pages[0])
    cells_elem = model.find("root")
    if cells_elem is None:
        return text, []
    notes = _tidy_names(cells_elem)
    cells = read_cells(model)
    wired = {end for c in cells if c.edge for end in (c.source, c.target) if end}
    for c in cells:
        m = lib.modules.get(c.attrs.get("module", "").strip()) if c.grtl in NODE_KINDS else None
        if m is not None and c.box is not None:
            pins = [x for x in cells if x.parent == c.id and x.grtl in ("pin", "stale")]
            note = _refresh_block(cells_elem, c, pins, m, wired)
            if note:
                notes.append(f"{c.attrs.get('instance', '').strip()} ({m.name}): {note}")
    if not notes:
        return text, []
    if root is not model and pages[0].find("mxGraphModel") is None:  # was compressed
        pages[0].text = None
        pages[0].append(model)
    ET.indent(root, space="  ")
    return ET.tostring(root, encoding="unicode") + "\n", notes


def _tidy_names(cells: ET.Element) -> list[str]:
    n = 0
    for e in cells:
        if e.get("grtl") is None:
            continue
        for k, v in list(e.attrib.items()):
            if (k in _NAMES or k.startswith("param_")) and v != v.strip():
                e.set(k, v.strip())
                n += 1
    return [f"removed stray line breaks from {n} name{'s' if n > 1 else ''}"] if n else []


def _refresh_block(cells: ET.Element, block: Cell, pins: list[Cell], m: ModuleInfo,
                   wired: set[str]) -> str:
    assert block.box is not None
    ports = {p.name: p for p in m.ports}
    live: dict[str, Cell] = {}
    gone: list[Cell] = []
    for c in pins:
        name = c.attrs.get("port", "").strip()
        p = ports.get(name)
        # The diagram's own idea of the direction: a port that turned around is a new one.
        if p is not None and name not in live and c.attrs.get("dir", p.direction) == p.direction:
            live[name] = c
        else:
            gone.append(c)
    added = [p for p in m.ports if p.name not in live and p.direction != "inout"]
    back = [c for c in live.values() if c.grtl == "stale"]
    leaving = [c for c in gone if c.grtl == "pin"]
    dropped = [c for c in gone if c.id not in wired]
    if not (added or back or leaving or dropped):
        return ""

    for c in dropped:
        cells.remove(c.elem)
    stale = [c for c in gone if c.id in wired]
    for c in stale:
        _restyle(c, "stale", merge_style(_style(c), STYLE["pin_stale"]))
        c.elem.set("tooltip", f"{m.name} has no such port any more")
    for name, c in live.items():
        if c.grtl == "stale":
            _restyle(c, "pin", STYLE["pin_in" if ports[name].direction == "input" else "pin_out"])
            c.elem.set("tooltip", ports[name].full_type)

    # What is there stays where it is (its wires are routed to it); new pins take the
    # free places. The next export puts them in the order of the module.
    sides: dict[str, list[Cell]] = {"input": [], "output": []}
    for c in [*live.values(), *stale]:
        sides[_side(c)].append(c)
    ids = {e.get("id") for e in cells}
    anchor = max((list(cells).index(c.elem) for c in pins if c not in dropped),
                 default=list(cells).index(block.elem))
    new: dict[str, list[ET.Element]] = {"input": [], "output": []}
    for p in added:
        cid = f"{block.id}:{p.name}"
        while cid in ids:
            cid += "_"
        ids.add(cid)
        style = STYLE["pin_in" if p.direction == "input" else "pin_out"]
        if p.iface is not None:
            style = merge_style(style, STYLE["pin_if"])
        o = add_object(cells, cid, "%port%", {"grtl": "pin", "port": p.name, "dir": p.direction},
                       style, block.id, Box(0, 0, PIN, PIN))
        o.set("tooltip", p.full_type)
        cells.remove(o)
        anchor += 1
        cells.insert(anchor, o)
        new[p.direction].append(o)

    unused = split_list(block.attrs.get("unused", ""))
    kept = [u for u in unused if u in ports and ports[u].direction == "output"]
    if kept != unused:
        block.elem.set("unused", ", ".join(kept))

    names = {k: [c.attrs.get("port", "") for c in v] + [e.get("port", "") for e in new[k]]
             for k, v in sides.items()}
    w, h = node_size(block.grtl or "block", block.attrs.get("instance", ""), m.name,
                     names["input"], names["output"])
    width, height = max(block.box.w, float(w)), max(block.box.h, float(h))
    for side, there in sides.items():
        x = -PIN / 2 if side == "input" else width - PIN / 2
        taken = {round(c.box.y) for c in there if c.box is not None}
        for c in there:
            _geometry(c.elem, x=x)
        i = 0
        for e in new[side]:
            while round(pin_offset(i)) in taken:
                i += 1
            _geometry(e, x=x, y=pin_offset(i))
            height = max(height, pin_offset(i) + PIN + 11)
            i += 1
    _geometry(block.elem, width=width, height=height)

    said = [f"+{p.name}" for p in added] + [f"+{c.attrs.get('port', '')}" for c in back]
    said += [f"-{c.attrs.get('port', '')}{' (still wired)' if c in stale else ''}" for c in leaving]
    return "pins " + ", ".join(said) if said else "pins tidied"


def _side(c: Cell) -> str:
    return "output" if c.attrs.get("dir") == "output" else "input"


def _style(c: Cell) -> str:
    mx = c.elem if c.elem.tag == "mxCell" else c.elem.find("mxCell")
    return "" if mx is None else mx.get("style", "")


def _restyle(c: Cell, grtl: str, style: str) -> None:
    c.elem.set("grtl", grtl)
    mx = c.elem.find("mxCell")
    if mx is not None:
        mx.set("style", style)


def _geometry(elem: ET.Element, **values: float) -> None:
    g = elem.find("mxCell/mxGeometry")
    if g is not None:
        for k, v in values.items():
            g.set(k, fmt(v))

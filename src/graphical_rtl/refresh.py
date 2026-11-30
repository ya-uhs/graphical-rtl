"""Updating a diagram in place when the lower modules changed.

Only what follows from the modules is touched: the pins of each block. It works on
the .drawio file alone, so it also helps when the YAML does not fit the modules any
more (that is exactly when the new pins are needed to fix it) or when the diagram
has edits that are not converted yet.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET

from .drawio import (
    INVERT_MARK,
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
    plain,
    read_cells,
    read_pages,
    split_list,
)
from .junctions import drop_stale
from .library import generic_parts, module_parts
from .schema import NODE_KINDS, LayoutRules
from .svlib import ModuleInfo, SvLibrary
from .tray import tray_members, tray_place, update_tray

# Attributes that are names: a stray newline typed in Edit Data breaks the label.
_NAMES = ("instance", "module", "name", "value", "port", "top", "filelist")


def sources_of(text: str) -> tuple[str, str] | None:
    """The file list and the symbols named on the diagram's title box ("" for none)."""
    pages = read_pages(text)
    for c in read_cells(page_model(pages[0])) if pages else []:
        if c.grtl == "design":
            return c.attrs.get("filelist", "").strip(), c.attrs.get("symbols", "").strip()
    return None


def tray_place_of(text: str) -> tuple[float, float] | None:
    """Where the parts tray of a diagram is (it may have been moved)."""
    try:
        pages = read_pages(text)
        return tray_place(read_cells(page_model(pages[0]))) if pages else None
    except (ET.ParseError, ValueError):
        return None


def refresh(text: str, lib: SvLibrary, annotate: bool = False,
            place: tuple[float, float] | None = None, keep_size: bool = False) -> tuple[str, list[str]]:
    """The diagram with its pins and parts tray matching the modules, and what was
    changed. annotate: also give parts that have no name yet ("u_and?") one."""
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
    n = len(cells_elem)
    drop_stale(cells_elem, cells)
    if len(cells_elem) != n:
        notes.append("took away branch dots that no longer fit the wires")
        cells = read_cells(model)
    tray = tray_members(cells)
    if annotate:
        notes += _annotate(cells, tray)
        notes += _turn_wires(cells, tray)
    wired = {end for c in cells if c.edge for end in (c.source, c.target) if end}
    for c in cells:
        module = c.attrs.get("module", "").strip()
        m = lib.modules.get(module) if c.grtl in NODE_KINDS and c.grtl != "stub" and c.id not in tray else None
        if m is not None and c.box is not None:
            pins = [x for x in cells if x.parent == c.id and x.grtl in ("pin", "stale")]
            note = _refresh_block(cells_elem, c, pins, m, wired, keep_size or m.symbol is not None)
            if note:
                notes.append(f"{c.attrs.get('instance', '').strip()} ({m.name}): {note}")
    design = next((c for c in cells if c.grtl == "design"), None)
    if design is not None:
        want = tray_rule(design.attrs.get("rule_parts", ""))
        logic = split_list(design.attrs.get("logic_modules", ""))
        parts = module_parts(lib, logic) if want != "none" else []
        parts = [*generic_parts(), *parts] if want == "all" else [p for p in parts if p.title not in lib.builtin]
        note = update_tray(cells_elem, read_cells(model), parts or None, place)
        if note:
            notes.append(note)
    if not notes:
        return text, []
    if root is not model and pages[0].find("mxGraphModel") is None:  # was compressed
        pages[0].text = None
        pages[0].append(model)
    ET.indent(root, space="  ")
    return ET.tostring(root, encoding="unicode") + "\n", notes


def _role(c: Cell | None) -> str:
    """"driver" or "sink": what a shape is to a wire ("" if that is not certain)."""
    if c is None:
        return ""
    direction = c.attrs.get("dir", "")
    if c.grtl == "const":
        return "driver"
    if c.grtl == "pin" and direction in ("input", "output"):
        return "driver" if direction == "output" else "sink"
    if c.grtl == "port" and direction in ("input", "output"):
        return "driver" if direction == "input" else "sink"
    return ""


_ENDS = (("exitX", "entryX"), ("exitY", "entryY"), ("exitDx", "entryDx"), ("exitDy", "entryDy"),
         ("exitPerimeter", "entryPerimeter"))


def _turn_wires(cells: list[Cell], tray: set[str]) -> list[str]:
    """Wires drawn from the input to the output: turn them round, so that the arrow
    points the way the signal goes."""
    by_id = {c.id: c for c in cells}
    turned = 0
    for e in cells:
        if not e.edge or e.id in tray:
            continue
        if (_role(by_id.get(e.source or "")), _role(by_id.get(e.target or ""))) != ("sink", "driver"):
            continue
        mx = e.elem if e.elem.tag == "mxCell" else e.elem.find("mxCell")
        if mx is None:
            continue
        mx.set("source", e.target or "")
        mx.set("target", e.source or "")
        style = dict(e.style)
        for a, b in _ENDS:
            va, vb = style.pop(a, None), style.pop(b, None)
            if vb is not None:
                style[a] = vb
            if va is not None:
                style[b] = va
        # The bubble of an inverted wire stays at the input.
        bubble = style.get("startArrow") == INVERT_MARK
        for k in ("startArrow", "startFill", "startSize", "endArrow", "endFill", "endSize"):
            style.pop(k, None)
        style.update({"endArrow": INVERT_MARK, "endFill": "0", "endSize": "8"} if bubble
                     else {"startArrow": "none", "endArrow": "block", "endFill": "1", "endSize": "4"})
        mx.set("style", "".join(f"{k}={v};" if v else f"{k};" for k, v in style.items()))
        arr = mx.find("mxGeometry/Array[@as='points']")
        if arr is not None:
            arr[:] = list(reversed(list(arr)))
        for c in cells:  # a text on it stays where it is
            g = c.elem.find("mxGeometry") if c.parent == e.id else None
            if g is not None and g.get("x"):
                g.set("x", fmt(-float(g.get("x", "0"))))
        turned += 1
    return [f"turned {turned} wire{'s' if turned > 1 else ''} round"] if turned else []


def _annotate(cells: list[Cell], tray: set[str]) -> list[str]:
    """"u_and?" -> u_and, u_and2, ... (the first that is free)."""
    used = {c.attrs.get(k, "").strip() for c in cells if c.id not in tray for k in ("instance", "name")}
    named: list[str] = []
    for c in cells:
        inst = c.attrs.get("instance", "").strip()
        if c.id in tray or not inst.endswith("?"):
            continue
        base, n = inst.rstrip("?"), 1
        if c.grtl == "stub" and base == "u_stub":
            base = f"u_{plain(c.attrs.get('module', ''))}"
        name = base
        while name in used:
            n += 1
            name = f"{base}{n}"
        used.add(name)
        c.elem.set("instance", name)
        c.attrs["instance"] = name
        named.append(name)
    return [f"named {', '.join(named)}"] if named else []


def tray_rule(text: str) -> str:
    try:
        return LayoutRules.model_validate({"parts": text.strip()} if text.strip() else {}).parts
    except ValueError:
        return "modules"  # reported by the import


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
                   wired: set[str], fixed: bool) -> str:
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
    if fixed:  # a symbol: as wide as it was drawn, and only as high as it has to be
        width, height = block.box.w, block.box.h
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

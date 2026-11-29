"""The project's own symbols: how its modules are drawn.

A draw.io file (`symbols:` in the YAML) with one block per module. Its shape, colours,
size, label and the heights of its pins are used wherever the module is drawn. It only
says how things look: what a pin is, is its attribute, as everywhere else. A drawing
nobody has touched since it was made does not count: that module stays a plain block.
"""

from __future__ import annotations

import hashlib
import xml.etree.ElementTree as ET
from pathlib import Path

from .drawio import PIN, Box, Cell, new_model, node_size, page_model, read_cells, read_pages, to_text
from .export import add_node
from .gates import Symbol, default_instance
from .schema import NODE_KINDS
from .svlib import SvError, SvLibrary

# What a symbol does not decide about: how the shape behaves in a diagram.
MADE = "grtl_made"
_BEHAVIOUR = {"connectable", "editable", "resizable", "rotatable", "movable", "deletable", "points",
              "container", "collapsible", "recursiveResize"}


def load_symbols(base: Path, name: str) -> dict[str, Symbol]:
    """The symbols of a design ("" for none)."""
    if not name:
        return {}
    path = base / name
    try:
        text = path.read_text()
    except OSError as e:
        raise SvError(f"cannot read the symbols file {path}: {e.strerror}") from e
    try:
        return read_symbols(text)
    except (ET.ParseError, ValueError) as e:
        raise SvError(f"{path}: {e}") from e


def read_drawings(text: str) -> tuple[dict[str, Symbol], set[str]]:
    """Every drawing in a symbols file, and which nobody has touched."""
    out: dict[str, Symbol] = {}
    untouched: set[str] = set()
    problems: list[str] = []
    for page in read_pages(text):
        cells = read_cells(page_model(page))
        for c in cells:
            module = c.attrs.get("module", "").strip()
            if c.grtl not in NODE_KINDS or not module:
                continue
            if module in out:
                problems.append(f"'{module}' is drawn twice  [cell: {c.id}]")
                continue
            got = _symbol(c, [x for x in cells if x.parent == c.id], module, problems)
            if got is not None:
                out[module] = got
                if c.attrs.get(MADE) == _mark(got):
                    untouched.add(module)
    if problems:
        raise ValueError("\n".join(["cannot use the symbols:", *(f"  {x}" for x in problems)]))
    return out, untouched


def read_symbols(text: str) -> dict[str, Symbol]:
    """The drawings that were changed."""
    drawn, untouched = read_drawings(text)
    return {m: s for m, s in drawn.items() if m not in untouched}


def _mark(s: Symbol) -> str:
    return hashlib.sha1(repr((s.style, s.w, s.h, sorted(s.rows), s.label, sorted(s.hidden))).encode()).hexdigest()[:12]


def mark_untouched(text: str, modules: set[str]) -> str:
    """Note on these drawings what they look like now, as made by us."""
    root = ET.fromstring(text)
    for page in root.findall("diagram"):
        if page.find("mxGraphModel") is None:
            model = page_model(page)
            page.text = None
            page.append(model)
    drawn, _ = read_drawings(to_text(root))
    for e in root.iter("object"):
        module = e.get("module", "").strip()
        if module in modules and module in drawn and e.get("grtl") in NODE_KINDS:
            e.set(MADE, _mark(drawn[module]))
    return to_text(root)


def _symbol(c: Cell, inside: list[Cell], module: str, problems: list[str]) -> Symbol | None:
    if c.box is None:
        return None
    n = len(problems)
    if c.style.get("rotation", "0") not in ("", "0"):
        problems.append(f"{module}: a rotated shape cannot be a symbol  [cell: {c.id}]")
    w, h = int(-(-round(c.box.w) // 10) * 10), round(c.box.h)
    rows: dict[str, int] = {}
    at: dict[tuple[str, int], Cell] = {}
    hidden: set[str] = set()
    for p in inside:
        port, side = p.attrs.get("port", "").strip(), p.attrs.get("dir", "input")
        if p.grtl != "pin" or not port or p.box is None:
            problems.append(f"{module}: only pins can be inside a symbol  [cell: {p.id}]")
            continue
        # Wires run on a 10 px grid.
        y = round((p.box.y + p.box.h / 2) / 10) * 10
        if not 0 < y < h:
            problems.append(f"{module}.{port}: the pin is outside of the shape  [cell: {p.id}]")
        elif (side, y) in at:
            other = at[side, y]
            problems.append(f"{module}: the pins {other.attrs['port']} and {port} are at the same height  "
                            f"[cell: {other.id}, {p.id}]")
        at[side, y] = p
        rows[port] = y - PIN // 2
        if p.style.get("noLabel") == "1":
            hidden.add(port)
    if len(problems) > n:
        return None
    style = "".join(f"{k}={v};" if v else f"{k};" for k, v in c.style.items() if k not in _BEHAVIOUR)
    below = 20 if c.style.get("verticalLabelPosition") == "bottom" else 0
    return Symbol(style, w, h, tuple(rows.items()), c.label or "%instance%", frozenset(hidden), below)


def write_symbols(old: str | None, lib: SvLibrary, modules: list[str], logic: set[str]) -> tuple[str, list[str]]:
    """The symbols file with a (plain) drawing of every module that has none yet, and
    which those are."""
    if old is None:
        mxfile = ET.Element("mxfile", {"host": "graphical-rtl"})
        page = ET.SubElement(mxfile, "diagram", {"id": "symbols", "name": "symbols"})
        _model, root = new_model(page)
    else:
        mxfile = ET.fromstring(old)
        page = mxfile.find("diagram")
        model = page_model(page) if page is not None else None
        found = model.find("root") if model is not None else None
        if page is None or model is None or found is None:
            raise SvError("the symbols file has no page")
        root = found
        if page.find("mxGraphModel") is None:  # was compressed
            page.text = None
            page.append(model)
    cells = [c for p in mxfile.findall("diagram") for c in read_cells(page_model(p))]
    have = {c.attrs.get("module", "").strip() for c in cells if c.grtl in NODE_KINDS}
    ids = {c.id for c in cells}
    top = max((c.box.y + c.box.h for c in cells if c.box is not None and c.parent == "1"), default=0.0)
    x, y, row = 40.0, top + 40, 0.0
    added: list[str] = []
    for name in modules:
        m = lib.modules.get(name)
        if m is None or name in have:
            continue
        kind, inst, s = "logic" if name in logic else "block", default_instance(name), m.symbol
        w, h = (s.w, s.h) if s is not None else node_size(
            kind, inst, name, [p.name for p in m.inputs], [p.name for p in m.outputs])
        if x > 40 and x + w > 1000:
            x, y, row = 40.0, y + row + 40, 0.0
        tmp = ET.Element("root")
        add_node(tmp, kind, inst, name, {}, [], [], m.ports, Box(x, y, w, h), s)
        for e in tmp:
            e.set("id", f"symbol:{name}" if e.get("port") is None else f"symbol:{name}.{e.get('port')}")
            while e.get("id") in ids:
                e.set("id", e.get("id", "") + "_")
            mx = e.find("mxCell")
            assert mx is not None
            if mx.get("parent") != "1":
                mx.set("parent", f"symbol:{name}")
            else:
                e.attrib.pop("unused", None)
                e.attrib.pop("placeholder", None)  # here typing changes the label itself
            # Here, unlike in a diagram, everything may be changed.
            style = [x for x in mx.get("style", "").split(";") if x and x.split("=")[0] not in _BEHAVIOUR]
            extra = ["container=1", "collapsible=0", "recursiveResize=0"] if e.get("port") is None else ["resizable=0"]
            mx.set("style", ";".join([*style, *extra]) + ";")
            root.append(e)
        added.append(name)
        x, row = x + w + 60, max(row, h + 20)
    if not added and old is not None:
        return old, []
    return mark_untouched(to_text(mxfile), set(added)), added

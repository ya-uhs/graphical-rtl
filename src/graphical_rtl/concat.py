"""How a concat is drawn: a dark box, its inputs on the left (the top one is the high
end), each with the bits it becomes."""

from __future__ import annotations

import xml.etree.ElementTree as ET

from .check import Resolved, width_expr
from .drawio import PIN, PITCH, STYLE, Box, Cell, add_object, fmt, merge_style, page_model, read_cells, read_pages
from .gates import Symbol
from .schema import CONCAT_OUT


def ranges(widths: list[int]) -> list[str]:
    """The bits that each input becomes, the first one being the high end."""
    out: list[str] = []
    top = sum(widths) - 1
    for w in widths:
        out.append(f"[{top}]" if w == 1 else f"[{top}:{top - w + 1}]")
        top -= w
    return out


def symbol(bits: list[str]) -> Symbol:
    n = max(len(bits), 1)
    w = -(-(24 + 6 * max((len(b) for b in bits), default=0)) // 10) * 10
    rows = [(f"in{i + 1}", (PITCH - PIN) // 2 + PITCH * i) for i in range(len(bits))]
    return Symbol(STYLE["concat"], max(w, 40), PITCH * n, (*rows, (CONCAT_OUT, PITCH * n // 2 - PIN // 2)),
                  hidden=frozenset({CONCAT_OUT}))


def bits_of(res: Resolved, name: str) -> list[str]:
    """What stands next to the inputs: the bits they become, or how many they are where
    that depends on a parameter."""
    pins = [p for n, p in res.pins[name].items() if n != CONCAT_OUT]
    if any(p.at for p in pins):
        return [f"{w} bit{'s' if w != '1' else ''}" for w in map(width_expr, pins)]
    return ranges([p.width for p in pins])


def add_concat(root: ET.Element, name: str, box: Box, bits: list[str]) -> None:
    sym = symbol(bits)
    rows = dict(sym.rows)
    add_object(root, f"node:{name}", "%instance%", {"grtl": "concat", "instance": name}, sym.style, "1", box,
               edits="instance")
    for i, text in enumerate(bits):
        add_input(root, f"pin:{name}.in{i + 1}", text, f"node:{name}", Box(-PIN / 2, rows[f"in{i + 1}"], PIN, PIN))
    add_object(root, f"pin:{name}.{CONCAT_OUT}", "", {"grtl": "pin", "port": CONCAT_OUT, "dir": "output"},
               STYLE["pin_out"], f"node:{name}", Box(box.w - PIN / 2, rows[CONCAT_OUT], PIN, PIN))


def add_input(root: ET.Element, cid: str, bits: str, parent: str, box: Box) -> None:
    style = merge_style(STYLE["pin_in"], STYLE["pin_concat"])
    add_object(root, cid, "%bits%", {"grtl": "pin", "dir": "input", "bits": bits}, style, parent, box)


def inputs_of(cells: list[Cell], concat: str) -> list[Cell]:
    """The input pins of a concat, from the top."""
    pins = [c for c in cells if c.parent == concat and c.grtl == "pin" and c.attrs.get("dir") != "output"]
    return sorted(pins, key=lambda c: c.box.y if c.box is not None else 0)


def mark_bits(text: str, res: Resolved) -> str:
    """The diagram with the bits written on the inputs of its concats (which are put on
    the left edge)."""
    root = ET.fromstring(text)
    pages = [root] if root.tag == "mxGraphModel" else read_pages(text) and list(root.findall("diagram"))
    if not pages:
        return text
    model = root if root.tag == "mxGraphModel" else page_model(pages[0])
    cells = read_cells(model)
    changed = False
    for c in cells:
        name = c.attrs.get("instance", "").strip()
        if c.grtl != "concat" or not res.is_concat(name):
            continue
        for pin, bits in zip(inputs_of(cells, c.id), bits_of(res, name)):
            for k, v in (("bits", bits), ("label", "%bits%"), ("placeholders", "1")):
                if pin.elem.get(k) != v:
                    pin.elem.set(k, v)
                    changed = True
            g = pin.elem.find("mxCell/mxGeometry")
            if g is not None and g.get("x") != fmt(-PIN / 2):  # dropped somewhere on it
                g.set("x", fmt(-PIN / 2))
                changed = True
            if pin.elem.get("placeholder") is not None:  # (a pin made for a stub)
                del pin.elem.attrib["placeholder"]
                changed = True
    if not changed:
        return text
    if root is not model and pages[0].find("mxGraphModel") is None:  # was compressed
        pages[0].text = None
        pages[0].append(model)
    ET.indent(root, space="  ")
    return ET.tostring(root, encoding="unicode") + "\n"

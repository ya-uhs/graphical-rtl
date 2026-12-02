"""draw.io file format: shapes, styles, reading and writing.

Shapes that are part of the circuit carry a ``grtl`` attribute:

    grtl="design"  title box: top, filelist, logic_modules, param_<NAME>
    grtl="block"   instance of a module: instance, module, param_<NAME>, unused
    grtl="logic"   same, drawn as a logic node
    grtl="pin"     child of a block: port   (inputs on the left, outputs on the right)
    grtl="concat"  joins signals: instance. Its input pins count from the top
    grtl="port"    top-level port: name, dir, type
    grtl="const"   constant: value
    grtl="label"   net label: name of a top-level port, next to a pin instead of a
                   wire to the port (input: left of the pin it drives; output:
                   right of the pin driving it)

Wires are plain edges between a driver (output pin, input port, constant) and a
sink (input pin, output port). An oval arrow head at the sink end means the
signal is inverted. A text on a wire ([7:0], .r) is the part of the signal that it
carries. Everything else is decoration and is kept verbatim.

Cell ids written by the exporter are derived from names, so the file diffs well:
``node:<inst>``, ``pin:<inst>.<port>``, ``port:<name>``, ``const:<sink>``,
``wire:<sink>`` (a wire is identified by its sink).
"""

from __future__ import annotations

import base64
import html
import re
import urllib.parse
import xml.etree.ElementTree as ET
import zlib
from dataclasses import dataclass, field

from .schema import Num, num

# ---------------------------------------------------------------------------
# Geometry
# ---------------------------------------------------------------------------

PIN = 10
PITCH = 20
HEADER = 40
CHAR_W = 7
PORT_H = 16


@dataclass
class Box:
    x: float
    y: float
    w: float
    h: float

    @property
    def right(self) -> float:
        return self.x + self.w

    @property
    def bottom(self) -> float:
        return self.y + self.h


def _ceil10(v: float) -> int:
    return int(-(-v // 10) * 10)


def node_size(kind: str, inst: str, module: str, ins: list[str], outs: list[str]) -> tuple[int, int]:
    n = max(len(ins), len(outs), 1)
    longest_in = max((len(p) for p in ins), default=0)
    longest_out = max((len(p) for p in outs), default=0)
    min_w = 100 if kind == "logic" else 160
    w = max(
        min_w,
        (longest_in + longest_out) * CHAR_W + 40,
        len(inst) * 8 + 24,
        len(module) * CHAR_W + 24,
    )
    return _ceil10(w), HEADER + n * PITCH + 6


def pin_offset(index: int) -> float:
    """y of a pin's top edge, relative to its block."""
    return HEADER + index * PITCH + (PITCH - PIN) / 2


def port_size(name: str) -> tuple[int, int]:
    return _ceil10(max(60, len(name) * CHAR_W + 28)), PORT_H


def const_size(text: str) -> tuple[int, int]:
    return _ceil10(max(40, len(text) * CHAR_W + 16)), PORT_H


def label_size(text: str) -> tuple[int, int]:
    return _ceil10(max(30, len(text) * 6.5 + 16)), PORT_H


def title_size(params: int) -> tuple[int, int]:
    return 320, 24 + 16 * params


# ---------------------------------------------------------------------------
# Styles
# ---------------------------------------------------------------------------

_FIXED = "resizable=0;rotatable=0;"
LOCK = "editable=0;" + _FIXED
# Parts can be deleted and copied, but typing does not change their text. draw.io takes
# an empty value as "not editable" when text would be typed (it compares it with 0 as a
# number), and as editable when it decides what may be deleted or copied (it compares it
# with "0" as text). editable=0 rules out both.
PART = "editable=;" + _FIXED
STYLE = {
    "block": "rounded=0;whiteSpace=wrap;html=1;verticalAlign=top;spacingTop=2;"
    "fillColor=#dae8fc;strokeColor=#6c8ebf;connectable=0;" + PART,
    "logic": "rounded=1;arcSize=10;whiteSpace=wrap;html=1;verticalAlign=top;spacingTop=2;"
    "fillColor=#fff2cc;strokeColor=#d6b656;connectable=0;" + PART,
    "stub": "rounded=0;whiteSpace=wrap;html=1;verticalAlign=top;spacingTop=2;dashed=1;dashPattern=8 4;"
    "fillColor=#f5f5f5;strokeColor=#888888;container=1;collapsible=0;recursiveResize=0;connectable=0;"
    "editable=;rotatable=0;",
    # The pins of a stub can be moved, renamed and deleted.
    "pin_stub": "movable=1;deletable=1;editable=1;",
    "gate": "html=1;fillColor=#fff2cc;strokeColor=#d6b656;fontSize=10;connectable=0;"
    "verticalLabelPosition=bottom;verticalAlign=top;" + PART,
    "pin_in": "rounded=0;html=1;fillColor=#ffffff;strokeColor=#333333;fontSize=10;"
    "labelPosition=right;verticalLabelPosition=middle;align=left;verticalAlign=middle;"
    "spacingLeft=3;points=[[0,0.5,0]];movable=0;deletable=0;" + LOCK,
    "pin_out": "rounded=0;html=1;fillColor=#ffffff;strokeColor=#333333;fontSize=10;"
    "labelPosition=left;verticalLabelPosition=middle;align=right;verticalAlign=middle;"
    "spacingRight=3;points=[[1,0.5,0]];movable=0;deletable=0;" + LOCK,
    "concat": "rounded=0;html=1;fillColor=#444444;strokeColor=#444444;fontSize=10;verticalLabelPosition=bottom;"
    "verticalAlign=top;container=1;collapsible=0;recursiveResize=0;connectable=0;rotatable=0;",
    "pin_concat": "fontColor=#ffffff;movable=1;deletable=1;",
    # The part of a signal that a wire carries, written on it.
    "select": "edgeLabel;html=1;align=center;verticalAlign=bottom;resizable=0;points=[];fontSize=11;fontStyle=1;"
    "fontColor=#b85450;labelBackgroundColor=none;spacingBottom=2;",
    # A port that the module does not have any more, with a wire still on it.
    "pin_stale": "fillColor=#f8cecc;strokeColor=#b85450;fontColor=#b85450;dashed=1;",
    "pin_unused": "fillColor=#cccccc;fontColor=#999999;",
    "port_in": "shape=step;perimeter=stepPerimeter;fixedSize=1;size=8;whiteSpace=wrap;html=1;"
    "fillColor=#d5e8d4;strokeColor=#82b366;fontSize=11;points=[[1,0.5,0]];" + _FIXED,
    "port_out": "shape=step;perimeter=stepPerimeter;fixedSize=1;size=8;whiteSpace=wrap;html=1;"
    "fillColor=#f8cecc;strokeColor=#b85450;fontSize=11;points=[[0,0.5,0]];" + _FIXED,
    "label": "rounded=1;arcSize=50;whiteSpace=wrap;html=1;fillColor=#ffffff;strokeColor=#82b366;"
    "fontColor=#2d6a1f;fontSize=10;points=[[1,0.5,0],[0,0.5,0]];" + _FIXED,
    "label_out": "strokeColor=#b85450;fontColor=#8a2c28;",
    "const": "rounded=1;whiteSpace=wrap;html=1;fillColor=#f5f5f5;strokeColor=#666666;"
    "fontSize=10;fontFamily=Courier New;points=[[1,0.5,0]];" + _FIXED,
    "junction": "shape=waypoint;sketch=0;fillStyle=solid;size=6;pointerEvents=1;points=[];fillColor=none;"
    "resizable=0;rotatable=0;perimeter=centerPerimeter;snapToPoint=1;",
    "design": "text;html=1;align=left;verticalAlign=top;whiteSpace=wrap;fontSize=12;"
    "spacingLeft=4;strokeColor=#999999;dashed=1;connectable=0;" + LOCK,
    "wire": "edgeStyle=orthogonalEdgeStyle;rounded=0;orthogonalLoop=1;jettySize=auto;html=1;"
    "exitX=1;exitY=0.5;exitDx=0;exitDy=0;entryX=0;entryY=0.5;entryDx=0;entryDy=0;"
    "startArrow=none;endArrow=block;endFill=1;endSize=4;",
    "wire_bus": "strokeWidth=2;",
    # SV interface: a wide two-headed wire (signals flow both ways)
    "wire_if": "strokeWidth=4;startArrow=none;endArrow=none;",
    "pin_if": "fillColor=#e1d5e7;strokeColor=#9673a6;fontStyle=1;",
    "wire_inv": "endArrow=oval;endFill=0;endSize=8;",
}


def parse_style(style: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for item in style.split(";"):
        if not item:
            continue
        k, _, v = item.partition("=")
        out[k] = v
    return out


def merge_style(*parts: str) -> str:
    d: dict[str, str] = {}
    for p in parts:
        d.update(parse_style(p))
    return style_text(d)


def style_text(style: dict[str, str]) -> str:
    return "".join(f"{k}={v};" if v or k == "editable" else f"{k};" for k, v in style.items())  # editable=: see PART


INVERT_MARK = "oval"
# Style key on automatically routed wires: fingerprint of their bends.
ROUTE_TAG = "grtlRoute"
# Title box attribute: which YAML version the diagram was exported from.
STAMP_ATTR = "grtl_base"

# ---------------------------------------------------------------------------
# File-level helpers
# ---------------------------------------------------------------------------


def decompress(text: str) -> str:
    raw = zlib.decompress(base64.b64decode(text), -15).decode("utf-8")
    return urllib.parse.unquote(raw)


def compress(xml: str) -> str:
    q = urllib.parse.quote(xml, safe="-_.!~*'()")
    c = zlib.compressobj(9, zlib.DEFLATED, -15)
    return base64.b64encode(c.compress(q.encode("utf-8")) + c.flush()).decode("ascii")


def fmt(v: float) -> str:
    return str(num(v))


def geometry(parent: ET.Element, box: Box | None = None, relative: bool = False,
             points: list[tuple[Num, Num]] | None = None) -> ET.Element:
    attrs: dict[str, str] = {}
    if box is not None:
        attrs = {"x": fmt(box.x), "y": fmt(box.y), "width": fmt(box.w), "height": fmt(box.h)}
    if relative:
        attrs["relative"] = "1"
    attrs["as"] = "geometry"
    g = ET.SubElement(parent, "mxGeometry", attrs)
    if points:
        arr = ET.SubElement(g, "Array", {"as": "points"})
        for x, y in points:
            ET.SubElement(arr, "mxPoint", {"x": fmt(x), "y": fmt(y)})
    return g


def add_object(root: ET.Element, cid: str, label: str, attrs: dict[str, str], style: str,
               parent: str, box: Box, edits: str | None = None) -> ET.Element:
    """`edits`: the attribute that typing on the shape (double click) changes."""
    o = ET.SubElement(root, "object", {"id": cid, "label": label, "placeholders": "1", **attrs})
    if edits is not None:
        o.set("placeholder", edits)
    c = ET.SubElement(o, "mxCell", {"style": style, "vertex": "1", "parent": parent})
    geometry(c, box)
    return o


def new_model(root_parent: ET.Element | None = None) -> tuple[ET.Element, ET.Element]:
    attrs = {
        "dx": "1400", "dy": "900", "grid": "1", "gridSize": "10", "guides": "1",
        "tooltips": "1", "connect": "1", "arrows": "1", "fold": "1", "page": "0",
        "pageScale": "1", "pageWidth": "1654", "pageHeight": "1169", "math": "0", "shadow": "0",
    }
    model = ET.Element("mxGraphModel", attrs)
    if root_parent is not None:
        root_parent.append(model)
    root = ET.SubElement(model, "root")
    ET.SubElement(root, "mxCell", {"id": "0"})
    ET.SubElement(root, "mxCell", {"id": "1", "parent": "0"})
    return model, root


def to_text(elem: ET.Element) -> str:
    ET.indent(elem, space="  ")
    return ET.tostring(elem, encoding="unicode") + "\n"


def raw(elem: ET.Element) -> str:
    """Canonical one-line XML of a cell, used to store decorations."""
    e = ET.fromstring(ET.tostring(elem, encoding="unicode"))
    for x in e.iter():
        x.tail = None
        if x.text is not None and not x.text.strip():
            x.text = None
    return ET.tostring(e, encoding="unicode")


# ---------------------------------------------------------------------------
# Reading cells
# ---------------------------------------------------------------------------


@dataclass
class Cell:
    id: str
    elem: ET.Element  # <mxCell>, <object> or <UserObject>
    attrs: dict[str, str]  # custom attributes (object/UserObject only)
    label: str
    style: dict[str, str]
    vertex: bool
    edge: bool
    parent: str | None
    source: str | None
    target: str | None
    box: Box | None
    points: list[tuple[float, float]] = field(default_factory=list[tuple[float, float]])

    @property
    def grtl(self) -> str | None:
        return self.attrs.get("grtl")

    @property
    def module(self) -> str:
        return self.attrs.get("module", "").strip()


_OBJ_TAGS = ("object", "UserObject")
_KNOWN_OBJ_ATTRS = ("id", "label", "placeholders", "placeholder", "tooltip", "link")


def read_pages(text: str) -> list[ET.Element]:
    """The <diagram> elements of a .drawio file (or a bare <mxGraphModel>)."""
    root = ET.fromstring(text)
    if root.tag == "mxGraphModel":
        d = ET.Element("diagram", {"id": "page1", "name": "Page-1"})
        d.append(root)
        return [d]
    if root.tag != "mxfile":
        raise ValueError(f"not a draw.io file (root element <{root.tag}>)")
    return list(root.findall("diagram"))


def page_model(diagram: ET.Element) -> ET.Element:
    model = diagram.find("mxGraphModel")
    if model is None:
        text = (diagram.text or "").strip()
        if not text:
            raise ValueError("empty draw.io page")
        model = ET.fromstring(decompress(text))
    return model


def unpack(diagram: ET.Element) -> ET.Element:
    """The model of a page, which is not compressed in it any more."""
    model = page_model(diagram)
    if diagram.find("mxGraphModel") is None:
        diagram.text = None
        diagram.append(model)
    return model


def first_model(root: ET.Element) -> ET.Element | None:
    """The model of the first page of a file, to be changed in place."""
    if root.tag == "mxGraphModel":
        return root
    page = root.find("diagram")
    return unpack(page) if page is not None else None


def first_cells(text: str) -> list[Cell]:
    pages = read_pages(text)
    return read_cells(page_model(pages[0])) if pages else []


def mx_of(elem: ET.Element) -> ET.Element | None:
    """The <mxCell> of a cell (which may be wrapped in an <object>)."""
    return elem if elem.tag == "mxCell" else elem.find("mxCell")


def read_cells(model: ET.Element) -> list[Cell]:
    root = model.find("root")
    if root is None:
        return []
    cells: list[Cell] = []
    for e in root:
        if e.tag not in ("mxCell", *_OBJ_TAGS):
            continue
        wrapped = e.tag != "mxCell"
        attrs = {k: v for k, v in e.attrib.items() if k not in _KNOWN_OBJ_ATTRS} if wrapped else {}
        found = mx_of(e)
        mx = found if found is not None else ET.Element("mxCell")
        g = mx.find("mxGeometry")
        box: Box | None = None
        points: list[tuple[float, float]] = []
        if g is not None:
            if g.get("relative") != "1" or mx.get("vertex") == "1":
                box = Box(float(g.get("x", 0)), float(g.get("y", 0)),
                          float(g.get("width", 0)), float(g.get("height", 0)))
            arr = g.find("Array[@as='points']")
            if arr is not None:
                points = [(float(p.get("x", 0)), float(p.get("y", 0))) for p in arr.findall("mxPoint")]
        cells.append(Cell(
            id=e.get("id", ""), elem=e, attrs=attrs, label=e.get("label" if wrapped else "value", ""),
            style=parse_style(mx.get("style", "")),
            vertex=mx.get("vertex") == "1", edge=mx.get("edge") == "1",
            parent=mx.get("parent"), source=mx.get("source"), target=mx.get("target"),
            box=box, points=points,
        ))
    return cells


def plain(text: str) -> str:
    """Text typed on a shape, without the HTML that draw.io may have put in it."""
    return html.unescape(re.sub(r"<[^>]*>", "", text)).replace("\xa0", " ").strip()


def read_names(text: str) -> dict[str, str]:
    """Cell id -> "port:<name>" / "node:<instance>" for the ports and blocks of a diagram."""
    out: dict[str, str] = {}
    for c in first_cells(text):
        if c.grtl == "port":
            out[c.id] = f"port:{plain(c.attrs.get('name', ''))}"
        elif "instance" in c.attrs:
            out[c.id] = f"node:{plain(c.attrs['instance'])}"
    return out


def split_list(text: str) -> list[str]:
    return [t for t in re.split(r"[\s,]+", text.strip()) if t]


def read_stamp(text: str) -> str | None:
    """The export stamp of a .drawio file (None if absent or unreadable)."""
    try:
        return next((c.attrs.get(STAMP_ATTR) or None for c in first_cells(text) if c.grtl == "design"), None)
    except (ET.ParseError, ValueError):
        return None

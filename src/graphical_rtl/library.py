"""draw.io shape library (File > Open Library) generated from the SV modules.

Each module becomes a shape with one pin per port (inputs left, outputs right)
and the attributes the importer needs (instance, module, param_*). Modules
matching `logic_modules` are drawn as logic nodes.
"""

from __future__ import annotations

import fnmatch
import html
import json
import xml.etree.ElementTree as ET
from typing import cast

from .drawio import (
    STYLE,
    Box,
    add_object,
    compress,
    decompress,
    const_size,
    label_size,
    merge_style,
    new_model,
    node_size,
    port_size,
    title_size,
)
from .export import add_node, rule_attrs
from .schema import LayoutRules
from .svlib import SvLibrary


def _entry(model: ET.Element, title: str, w: float, h: float) -> dict[str, object]:
    xml = ET.tostring(model, encoding="unicode")
    return {"xml": compress(xml), "w": w, "h": h, "title": title, "aspect": "fixed"}


def build_library(lib: SvLibrary, filelist: str, logic_modules: list[str], top: str = "") -> str:
    entries: list[dict[str, object]] = []

    # design (title) shape
    model, root = new_model()
    w, h = title_size(0)
    add_object(root, "grtl:design", "<b>%top%</b>",
               {"grtl": "design", "top": top, "filelist": filelist,
                "logic_modules": ", ".join(logic_modules), **rule_attrs(LayoutRules())},
               STYLE["design"], "1", Box(0, 0, w, h))
    entries.append(_entry(model, "design (top, filelist, param_*)", w, h))

    # ports and constant
    for direction in ("input", "output"):
        model, root = new_model()
        w, h = port_size("port_name")
        add_object(root, f"port:{direction}", "%name%",
                   {"grtl": "port", "name": f"new_{direction}", "dir": direction, "type": ""},
                   STYLE["port_in" if direction == "input" else "port_out"], "1", Box(0, 0, w, h),
                   edits="name")
        entries.append(_entry(model, f"{direction} port", w, h))
    model, root = new_model()
    w, h = label_size("port_name")
    add_object(root, "label:new", "%name%", {"grtl": "label", "name": "clk"},
               STYLE["label"], "1", Box(0, 0, w, h), edits="name")
    entries.append(_entry(model, "net label (name of a top-level port)", w, h))

    model, root = new_model()
    w, h = const_size("1'b0")
    add_object(root, "const:new", "%value%", {"grtl": "const", "value": "1'b0"},
               STYLE["const"], "1", Box(0, 0, w, h), edits="value")
    entries.append(_entry(model, "constant", w, h))

    # inverted wire (oval at the sink end)
    model, root = new_model()
    e = ET.SubElement(root, "mxCell", {"id": "wire:new", "edge": "1", "parent": "1",
                                       "style": merge_style(STYLE["wire"], STYLE["wire_inv"])})
    g = ET.SubElement(e, "mxGeometry", {"width": "80", "relative": "1", "as": "geometry"})
    ET.SubElement(g, "mxPoint", {"x": "0", "y": "0", "as": "sourcePoint"})
    ET.SubElement(g, "mxPoint", {"x": "80", "y": "0", "as": "targetPoint"})
    entries.append(_entry(model, "inverted wire", 80, 10))

    # modules
    for name, m in sorted(lib.modules.items()):
        kind = "logic" if any(fnmatch.fnmatchcase(name, p) for p in logic_modules) else "block"
        inst = f"u_{name}"
        ins = [p.name for p in m.inputs]
        outs = [p.name for p in m.outputs]
        w, h = node_size(kind, inst, name, ins, outs)
        model, root = new_model()
        add_node(root, kind, inst, name, {}, [p.name for p in m.params], [], m.ports,
                 Box(0, 0, w, h))
        entries.append(_entry(model, name, w, h))

    body = json.dumps(entries, indent=1)
    return f"<mxlibrary>{html.escape(body, quote=False)}</mxlibrary>\n"


def same_library(a: str, b: str) -> bool:
    """Whether two library files hold the same shapes. The shapes are deflated, and
    zlib builds (macOS vs Linux) produce different bytes for the same input, so the
    shapes are compared after decompressing them."""
    if a == b:
        return True
    try:
        return _shapes(a) == _shapes(b)
    except (ValueError, KeyError, TypeError):
        return False


def _shapes(text: str) -> list[dict[str, object]]:
    start, end = text.index("<mxlibrary>") + len("<mxlibrary>"), text.rindex("</mxlibrary>")
    entries = cast(list[dict[str, object]], json.loads(html.unescape(text[start:end])))
    return [{**e, "xml": decompress(str(e["xml"]))} for e in entries]

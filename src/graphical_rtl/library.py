"""The shapes to draw with: those of every design, and one per SV module.

A module becomes a shape with one pin per port (inputs left, outputs right)
and the attributes the importer needs (instance, module, param_*). Modules
matching `logic_modules` are drawn as logic nodes.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from dataclasses import dataclass

from .concat import add_concat, add_input, symbol
from .drawio import (
    STYLE,
    Box,
    add_object,
    HEADER,
    PIN,
    PITCH,
    geometry,
    const_size,
    label_size,
    merge_style,
    new_model,
    node_size,
    port_size,
)
from .export import add_node
from .gates import GATES, ORDER, default_instance
from .schema import matches
from .svlib import ModuleInfo, PortInfo, SvLibrary


@dataclass(frozen=True)
class Part:
    """A shape to draw with: its cells (a model of its own) and size."""

    title: str
    model: ET.Element
    w: float
    h: float
    below: float = 0  # room for a label under the shape
    group: str = ""  # parts of a group are kept together


def generic_parts() -> list[Part]:
    """Ports, constant and net label."""
    out: list[Part] = []
    for direction in ("input", "output"):
        model, root = new_model()
        w, h = port_size("port_name")
        add_object(root, f"port:{direction}", "%name%",
                   {"grtl": "port", "name": f"new_{direction}", "dir": direction, "type": ""},
                   STYLE["port_in" if direction == "input" else "port_out"], "1", Box(0, 0, w, h),
                   edits="name")
        out.append(Part(f"{direction} port", model, w, h))
    model, root = new_model()
    w, h = label_size("port_name")
    add_object(root, "label:new", "%name%", {"grtl": "label", "name": "clk"},
               STYLE["label"], "1", Box(0, 0, w, h), edits="name")
    out.append(Part("net label (name of a top-level port)", model, w, h))
    model, root = new_model()
    w, h = const_size("1'b0")
    add_object(root, "const:new", "%value%", {"grtl": "const", "value": "1'b0"},
               STYLE["const"], "1", Box(0, 0, w, h), edits="value")
    out.append(Part("constant", model, w, h))
    # draw.io's own waypoint: where a wire branches
    model, root = new_model()
    e = ET.SubElement(root, "mxCell", {"id": "junction:new", "style": STYLE["junction"], "vertex": "1", "parent": "1"})
    geometry(e, Box(0, 0, 20, 20))
    out.append(Part("junction (a wire branches)", model, 20, 20))
    return out


def stub_parts() -> list[Part]:
    """A block whose module is yet to be written, and more pins for it."""
    out: list[Part] = []
    model, root = new_model()
    w, h = 160, HEADER + 2 * PITCH + 6
    pins = [PortInfo("in", "input", "logic", 1), PortInfo("out", "output", "logic", 1)]
    add_node(root, "stub", "u_stub?", "new_module", {}, [], [], pins, Box(0, 0, w, h), None,
             {"in": "input logic", "out": "output logic"})
    block = root.find("object")
    mx = block.find("mxCell") if block is not None else None
    assert block is not None and mx is not None
    block.set("label", "%module%")  # typing on it names the module
    block.set("placeholder", "module")
    mx.set("style", merge_style(mx.get("style", ""), "editable=1;"))
    out.append(Part("stub (module to be written)", model, w, h))
    for direction, x in (("input", 0), ("output", 60)):
        model, root = new_model()
        style = merge_style(STYLE["pin_in" if direction == "input" else "pin_out"], STYLE["pin_stub"])
        add_object(root, f"pin:new_{direction}", "%port%", {"grtl": "pin", "port": f"new_{direction}[7:0]",
                                                          "dir": direction},
                   style, "1", Box(x, 0, PIN, PIN), edits="port")
        out.append(Part(f"{direction} pin of a stub (drop it on one)", model, 70, PIN))
    return out


def concat_parts() -> list[Part]:
    """What joins signals, and more inputs for it."""
    model, root = new_model()
    bits = ["", ""]
    s = symbol(bits)
    add_concat(root, "u_cat?", Box(0, 0, s.w, s.h), bits)
    out = [Part("concat (joins signals; the top one is the high end)", model, s.w, s.h, s.below)]
    model, root = new_model()
    add_input(root, "pin:new", "", "1", Box(0, 0, PIN, PIN))
    out.append(Part("input of a concat (drop it on one)", model, PIN, PIN))
    return out


def inverted_wire() -> Part:
    """A wire with an oval at the sink end."""
    model, root = new_model()
    e = ET.SubElement(root, "mxCell", {"id": "wire:new", "edge": "1", "parent": "1",
                                       "style": merge_style(STYLE["wire"], STYLE["wire_inv"])})
    g = ET.SubElement(e, "mxGeometry", {"width": "80", "relative": "1", "as": "geometry"})
    ET.SubElement(g, "mxPoint", {"x": "0", "y": "0", "as": "sourcePoint"})
    ET.SubElement(g, "mxPoint", {"x": "80", "y": "0", "as": "targetPoint"})
    return Part("inverted wire", model, 80, 10)


def module_size(m: ModuleInfo, kind: str) -> tuple[int, int]:
    if m.symbol is not None:
        return m.symbol.w, m.symbol.h
    return node_size(kind, default_instance(m.name), m.name, [p.name for p in m.inputs], [p.name for p in m.outputs])


def module_parts(lib: SvLibrary, logic_modules: list[str]) -> list[Part]:
    """One shape per module: the built-in parts, then those of the file list."""
    out: list[Part] = []
    builtin = [*(n for n in ORDER if n in lib.builtin), *sorted(set(lib.builtin) - set(ORDER))]
    for name in [*builtin, *sorted(n for n in lib.modules if n not in lib.builtin and n not in lib.stubs)]:
        m = lib.modules.get(name)
        if m is None:
            continue
        kind = "logic" if name in lib.builtin or matches(name, logic_modules) else "block"
        inst, s = default_instance(name), m.symbol
        w, h = module_size(m, kind)
        model, root = new_model()
        add_node(root, kind, inst, name, {}, [p.name for p in m.params], [], m.ports, Box(0, 0, w, h), s)
        out.append(Part(name, model, w, h, s.below if s is not None else 0,
                        "modules" if name not in lib.builtin else "gates" if name in GATES else "registers"))
    return out

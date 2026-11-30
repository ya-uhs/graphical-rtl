"""draw.io -> YAML: edits people make, and the errors for anything ambiguous."""

from __future__ import annotations

import random
import re
import string
import xml.etree.ElementTree as ET
from collections.abc import Callable

import pytest

from graphical_rtl.check import Resolved
from graphical_rtl.export import export_drawio
from graphical_rtl.importer import ImportFailed, Imported, import_drawio
from graphical_rtl.schema import Layout, design_to_data
from graphical_rtl.svlib import SvLibrary

from .conftest import VPIPE

Edit = Callable[[ET.Element], None]


def _cells(root: ET.Element) -> ET.Element:
    cells = root.find("diagram/mxGraphModel/root")
    assert cells is not None
    return cells


def _find(root: ET.Element, cid: str) -> ET.Element:
    for e in _cells(root):
        if e.get("id") == cid:
            return e
    raise KeyError(cid)


def _mx(e: ET.Element) -> ET.Element:
    mx = e if e.tag == "mxCell" else e.find("mxCell")
    assert mx is not None
    return mx


def _run(resolved: Resolved, lib: SvLibrary, edit: Edit) -> Imported:
    text, _ = export_drawio(resolved, Layout())
    root = ET.fromstring(text)
    edit(root)
    return import_drawio(ET.tostring(root, encoding="unicode"), VPIPE, lib)


def _errors(resolved: Resolved, lib: SvLibrary, edit: Edit) -> str:
    with pytest.raises(ImportFailed) as ei:
        _run(resolved, lib, edit)
    return "\n".join(ei.value.messages)


def _edge(cid: str, source: str | None, target: str | None, style: str = "") -> ET.Element:
    attrs = {"id": cid, "style": style, "edge": "1", "parent": "1"}
    if source:
        attrs["source"] = source
    if target:
        attrs["target"] = target
    e = ET.Element("mxCell", attrs)
    g = ET.SubElement(e, "mxGeometry", {"relative": "1", "as": "geometry"})
    if not source:
        ET.SubElement(g, "mxPoint", {"x": "0", "y": "0", "as": "sourcePoint"})
    if not target:
        ET.SubElement(g, "mxPoint", {"x": "50", "y": "0", "as": "targetPoint"})
    return e


# -- edits that are fine -------------------------------------------------------


def test_cell_ids_do_not_matter(resolved: Resolved, lib: SvLibrary) -> None:
    """Shapes drawn in draw.io get random ids; only attributes and wiring count."""

    def edit(root: ET.Element) -> None:
        rnd = random.Random(1)
        new: dict[str, str] = {}
        for e in _cells(root):
            cid = e.get("id", "")
            if cid not in ("0", "1"):
                new[cid] = "".join(rnd.choices(string.ascii_letters, k=12)) + "-1"
        for e in root.iter():
            for a in ("id", "parent", "source", "target"):
                v = e.get(a)
                if v is not None and v in new:
                    e.set(a, new[v])

    imp = _run(resolved, lib, edit)
    assert design_to_data(imp.design) == design_to_data(resolved.design)


def test_wire_drawn_backwards(resolved: Resolved, lib: SvLibrary) -> None:
    def edit(root: ET.Element) -> None:
        mx = _mx(_find(root, "wire:u_mux.sel"))
        s, t = mx.get("source", ""), mx.get("target", "")
        mx.set("source", t)
        mx.set("target", s)

    imp = _run(resolved, lib, edit)
    assert imp.design.nodes["u_mux"].connect["sel"] == "u_sel_reg.q"


def test_bubble_inverts(resolved: Resolved, lib: SvLibrary) -> None:
    def edit(root: ET.Element) -> None:
        mx = _mx(_find(root, "wire:u_mux.sel"))
        mx.set("style", mx.get("style", "") + "endArrow=oval;endFill=0;")

    imp = _run(resolved, lib, edit)
    assert imp.design.nodes["u_mux"].connect["sel"] == "~u_sel_reg.q"


# -- errors ------------------------------------------------------------------------


def test_floating_wire(resolved: Resolved, lib: SvLibrary) -> None:
    def edit(root: ET.Element) -> None:
        del _mx(_find(root, "wire:u_mux.sel")).attrib["source"]

    msg = _errors(resolved, lib, edit)
    assert "floating wire" in msg and "wire:u_mux.sel" in msg


def test_wire_to_shape_without_attributes(resolved: Resolved, lib: SvLibrary) -> None:
    def edit(root: ET.Element) -> None:
        box = ET.fromstring('<mxCell id="box1" value="?" style="" vertex="1" parent="1">'
                            '<mxGeometry x="0" y="0" width="40" height="20" as="geometry"/></mxCell>')
        _cells(root).append(box)
        _mx(_find(root, "wire:u_mux.sel")).set("source", "box1")

    msg = _errors(resolved, lib, edit)
    assert "without grtl attributes" in msg and "box1" in msg and "wire:u_mux.sel" in msg


def test_unconnected_pin(resolved: Resolved, lib: SvLibrary) -> None:
    def edit(root: ET.Element) -> None:
        _cells(root).remove(_find(root, "wire:u_bright.offset"))

    msg = _errors(resolved, lib, edit)
    assert re.search(r"u_bright\.offset: input is not connected .*pin:u_bright\.offset", msg)
    assert re.search(r"input port 'cfg_offset' is not connected .*port:cfg_offset", msg)


def test_two_drivers_on_one_pin(resolved: Resolved, lib: SvLibrary) -> None:
    def edit(root: ET.Element) -> None:
        _cells(root).append(_edge("extra", "port:cfg_use_tpg", "pin:u_mux.sel"))

    msg = _errors(resolved, lib, edit)
    assert "u_mux.sel is driven by 2 wires" in msg and "extra" in msg and "wire:u_mux.sel" in msg


def test_output_to_output(resolved: Resolved, lib: SvLibrary) -> None:
    def edit(root: ET.Element) -> None:
        _cells(root).append(_edge("oo", "pin:u_tpg.m_axis_tvalid", "pin:u_mux.m_axis_tvalid"))

    msg = _errors(resolved, lib, edit)
    assert "two drivers" in msg and "[cell: oo]" in msg


def test_wire_to_block_body(resolved: Resolved, lib: SvLibrary) -> None:
    def edit(root: ET.Element) -> None:
        _mx(_find(root, "wire:u_mux.sel")).set("target", "node:u_mux")

    msg = _errors(resolved, lib, edit)
    assert "body of 'u_mux'" in msg


def test_duplicate_instance(resolved: Resolved, lib: SvLibrary) -> None:
    def edit(root: ET.Element) -> None:
        _find(root, "node:u_oreg").set("instance", "u_bright")

    msg = _errors(resolved, lib, edit)
    assert "'u_bright' is used by two shapes" in msg and "node:u_oreg" in msg


def test_bubble_on_driver_end(resolved: Resolved, lib: SvLibrary) -> None:
    def edit(root: ET.Element) -> None:
        mx = _mx(_find(root, "wire:u_mux.sel"))
        mx.set("style", mx.get("style", "") + "startArrow=oval;")

    msg = _errors(resolved, lib, edit)
    assert "sink) end" in msg


def test_stale_pin(resolved: Resolved, lib: SvLibrary) -> None:
    def edit(root: ET.Element) -> None:
        _find(root, "pin:u_mux.sel").set("port", "select")

    msg = _errors(resolved, lib, edit)
    assert "has no port 'select'" in msg and "pin:u_mux.sel" in msg


def test_label_errors(resolved: Resolved, lib: SvLibrary) -> None:
    def edit(root: ET.Element) -> None:
        lbl = ET.fromstring('<object id="lb" label="%name%" placeholders="1" grtl="label" name="clkx">'
                            '<mxCell style="" vertex="1" parent="1">'
                            '<mxGeometry x="0" y="0" width="40" height="16" as="geometry"/></mxCell></object>')
        _cells(root).append(lbl)
        _mx(_find(root, "wire:u_sel_reg.clk")).set("source", "lb")

    msg = _errors(resolved, lib, edit)
    assert "no top-level port 'clkx'" in msg and "wire:u_sel_reg.clk" in msg

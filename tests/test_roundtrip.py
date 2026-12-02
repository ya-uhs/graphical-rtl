"""YAML -> draw.io -> YAML must give back the same files."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from itertools import pairwise
from pathlib import Path

import pytest

from graphical_rtl.check import Resolved, resolve
from graphical_rtl.drawio import Box
from graphical_rtl.export import auto_layout, export_drawio, route_wires, wire_ends
from graphical_rtl.importer import import_drawio
from graphical_rtl.schema import Design, Layout, design_to_data, layout_to_data
from graphical_rtl.svlib import SvLibrary
from graphical_rtl.sync import Paths, do_export, do_import, read_drawio, same_as_yaml

from .conftest import VPIPE, VPIPE_YAML


def test_yaml_drawio_yaml(resolved: Resolved, layout: Layout, lib: SvLibrary) -> None:
    text, lay = export_drawio(resolved, layout)
    imp = import_drawio(text, VPIPE, lib)
    assert design_to_data(imp.design) == design_to_data(resolved.design)
    assert layout_to_data(imp.layout) == layout_to_data(lay)


def test_roundtrip_without_layout(resolved: Resolved, lib: SvLibrary) -> None:
    """Auto-placed diagram: the importer reads back exactly the placed positions."""
    text, lay = export_drawio(resolved, Layout())
    imp = import_drawio(text, VPIPE, lib)
    assert design_to_data(imp.design) == design_to_data(resolved.design)
    assert layout_to_data(imp.layout) == layout_to_data(lay)
    assert set(lay.nodes) == set(resolved.design.nodes)
    assert set(lay.ports) == set(resolved.design.ports)


def test_files_are_stable(workdir: Path) -> None:
    """export -> import -> export through the files changes nothing."""
    p = Paths.for_design(workdir / "vpipe_top.yaml")
    yaml_before = p.yaml.read_text()
    do_export(p, lambda _m: None)
    drawio1, layout1 = p.drawio.read_text(), p.layout.read_text()
    do_import(p, lambda _m: None)
    assert p.yaml.read_text() == yaml_before  # comments, order and style survive
    assert p.layout.read_text() == layout1
    do_export(p, lambda _m: None)
    assert p.drawio.read_text() == drawio1


DECOR_TEXT = (
    '<mxCell id="note1" value="Video pipeline (MVP)" '
    'style="text;html=1;fontSize=16;" vertex="1" parent="1">'
    '<mxGeometry x="300" y="-120" width="240" height="30" as="geometry"/></mxCell>'
)
DECOR_FRAME = (
    '<mxCell id="frame1" value="" style="rounded=1;dashed=1;fillColor=none;" vertex="1" parent="1">'
    '<mxGeometry x="280" y="60" width="420" height="380" as="geometry"/></mxCell>'
)
DECOR_ARROW = (
    '<mxCell id="arrow1" style="endArrow=classic;" edge="1" parent="1" source="note1" target="frame1">'
    '<mxGeometry relative="1" as="geometry"/></mxCell>'
)
EXTRA_PAGE = (
    '<diagram id="notes" name="notes"><mxGraphModel><root><mxCell id="0"/>'
    '<mxCell id="1" parent="0"/></root></mxGraphModel></diagram>'
)


def _add_decorations(text: str) -> str:
    root = ET.fromstring(text)
    cells = root.find("diagram/mxGraphModel/root")
    assert cells is not None
    for i, xml in enumerate((DECOR_FRAME, DECOR_TEXT, DECOR_ARROW)):
        cells.insert(2 + i, ET.fromstring(xml))
    root.append(ET.fromstring(EXTRA_PAGE))
    return ET.tostring(root, encoding="unicode")


def test_decorations_survive(resolved: Resolved, layout: Layout, lib: SvLibrary) -> None:
    text, _ = export_drawio(resolved, layout)
    imp = import_drawio(_add_decorations(text), VPIPE, lib)
    assert len(imp.layout.decorations) == 3
    assert len(imp.layout.pages) == 1
    assert 'value="Video pipeline (MVP)"' in imp.layout.decorations[1]
    # They come back on export, and the next import is identical.
    text2, _ = export_drawio(resolve(imp.design, lib), imp.layout)
    imp2 = import_drawio(text2, VPIPE, lib)
    assert layout_to_data(imp2.layout) == layout_to_data(imp.layout)
    assert design_to_data(imp2.design) == design_to_data(imp.design)


def test_inversion_and_constants_roundtrip(design: Design, lib: SvLibrary) -> None:
    d = design.model_copy(deep=True)
    d.nodes["u_sel_and"].connect["b"] = "~cfg_tpg_en"
    d.nodes["u_tpg"].connect["pattern_sel"] = "2'd1"
    del d.ports["cfg_pattern"]
    res = resolve(d, lib)
    text, lay = export_drawio(res, Layout())
    assert "endArrow=oval" in text
    assert "value=\"2'd1\"" in text
    imp = import_drawio(text, VPIPE, lib)
    assert design_to_data(imp.design) == design_to_data(d)
    assert layout_to_data(imp.layout) == layout_to_data(lay)


def test_example_files_in_sync() -> None:
    """The checked-in example diagram matches its YAML."""
    p = Paths.for_design(VPIPE_YAML)
    assert same_as_yaml(p, read_drawio(p)) == []


# -- routing -------------------------------------------------------------------


def _crosses(a: tuple[float, float], b: tuple[float, float], box: Box) -> bool:
    """Does the axis-aligned segment a-b enter the interior of the box?"""
    (x0, y0), (x1, y1) = a, b
    lo_x, hi_x, lo_y, hi_y = min(x0, x1), max(x0, x1), min(y0, y1), max(y0, y1)
    return lo_x < box.right and hi_x > box.x and lo_y < box.bottom and hi_y > box.y


@pytest.mark.parametrize("use_layout", [False, True])
def test_wires_avoid_shapes(resolved: Resolved, layout: Layout, use_layout: bool) -> None:
    lay0 = layout if use_layout else Layout()
    lay, geo = auto_layout(resolved, lay0)
    routes = route_wires(resolved, lay, geo)
    shapes = (list(geo.nodes.values()) + list(geo.ports.values()) + list(geo.consts.values())
              + list(geo.labels.values()))
    for sink in resolved.sinks:
        ends = wire_ends(resolved, geo, sink)
        assert ends is not None
        pts = [ends[0], *routes.get(sink, []), ends[1]]
        if sink in geo.labels:
            assert ends[0][1] == ends[1][1]  # a label's wire is a short straight line
            continue
        if sink not in routes or not routes[sink]:
            assert ends[0][1] == ends[1][1], f"{sink}: not routed"  # straight wire
        for a, b in pairwise(pts):
            assert a[0] == b[0] or a[1] == b[1], f"{sink}: diagonal segment {a}-{b}"
            for box in shapes:
                assert not _crosses(a, b, box), f"{sink}: segment {a}-{b} crosses a shape"


def test_auto_routes_not_saved_but_manual_bends_are(resolved: Resolved, lib: SvLibrary) -> None:
    text, _ = export_drawio(resolved, Layout())
    imp = import_drawio(text, VPIPE, lib)
    assert imp.layout.wires == {}  # automatic routes are recomputed on export
    # Move one bend by hand.
    root = ET.fromstring(text)
    wire = next(e for e in root.iter("mxCell")
                if e.get("id", "").startswith("wire:") and e.find("mxGeometry/Array") is not None)
    pt = wire.find("mxGeometry/Array/mxPoint")
    assert pt is not None
    pt.set("y", str(float(pt.get("y", "0")) + 10))
    imp2 = import_drawio(ET.tostring(root, encoding="unicode"), VPIPE, lib)
    sink = wire.get("id", "")[len("wire:"):]
    assert list(imp2.layout.wires) == [sink]
    text2, _ = export_drawio(resolve(imp2.design, lib), imp2.layout)
    assert f'id="wire:{sink}"' in text2
    kept = next(e for e in ET.fromstring(text2).iter("mxCell") if e.get("id") == f"wire:{sink}")
    assert "grtlRoute" not in kept.get("style", "")


def test_net_labels(resolved: Resolved, lib: SvLibrary) -> None:
    """Inputs (clk ...) and outputs (s_axis_tready) drawn as labels at the pins."""
    lay0 = Layout()
    lay0.rules.net_labels = ["clk", "rst_n", "s_axis_*"]
    text, lay = export_drawio(resolved, lay0)
    root = ET.fromstring(text)
    edges = [e for e in root.iter("mxCell") if e.get("edge") == "1"]
    assert not any(e.get("source") in ("port:clk", "port:rst_n") for e in edges)
    assert not any(e.get("target") == "port:s_axis_tready" for e in edges)
    assert "u_tpg.clk" in lay.labels and "s_axis_tready" in lay.labels
    assert any(e.get("source") == "pin:u_mux.s0_axis_tready" and e.get("target") == "label:s_axis_tready"
               for e in edges)
    imp = import_drawio(text, VPIPE, lib)
    assert design_to_data(imp.design) == design_to_data(resolved.design)
    assert layout_to_data(imp.layout) == layout_to_data(lay)
    # A label drawn by hand in draw.io is kept even when no rule asks for it.
    imp.layout.rules.net_labels = []
    _text2, lay2 = export_drawio(resolve(imp.design, lib), imp.layout)
    assert lay2.labels == lay.labels

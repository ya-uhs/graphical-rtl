"""YAML -> draw.io.

The diagram is fully determined by the connection file and the layout file.
Shapes with no entry in the layout are placed automatically with a simple
layered arrangement (people are expected to move them afterwards).
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
import xml.etree.ElementTree as ET
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import cast

from .check import Resolved, driver_key
from .concat import add_concat, bits_of, symbol
from .gates import Symbol
from .junctions import add_dots
from .stubs import pin_text
from .route import Point, Wire, route_all, route_tag
from .svlib import PortInfo
from .drawio import (
    LOCK,
    PIN,
    PITCH,
    PORT_H,
    ROUTE_TAG,
    STAMP_ATTR,
    STYLE,
    Box,
    add_object,
    HEADER,
    const_size,
    fmt,
    label_size,
    geometry,
    merge_style,
    new_model,
    node_size,
    page_model,
    pin_offset,
    port_size,
    read_cells,
    read_pages,
    title_size,
    to_text,
)
from .schema import (
    RULE_FIELDS,
    SV_FIELDS,
    XY,
    ConcatNode,
    Const,
    Design,
    Layout,
    LayoutRules,
    PinRef,
    PortRef,
    Source,
    StubNode,
    SvStyle,
    design_to_data,
    layout_to_data,
    num,
)

PORT_GAP = 60
BLOCK_LABEL = '<b>%instance%</b><br><font style="font-size:10px">%module%'
LABEL_GAP = 10  # between a net label and its pin


@dataclass
class Geometry:
    nodes: dict[str, Box] = field(default_factory=dict[str, Box])
    pins: dict[str, Box] = field(default_factory=dict[str, Box])  # absolute
    ports: dict[str, Box] = field(default_factory=dict[str, Box])
    consts: dict[str, Box] = field(default_factory=dict[str, Box])
    labels: dict[str, Box] = field(default_factory=dict[str, Box])  # by sink
    title: Box | None = None


def _snap(v: float) -> int:
    return int(round(v / 10.0) * 10)


def symbol_of(res: Resolved, name: str) -> Symbol | None:
    node = res.design.nodes[name]
    return symbol(bits_of(res, name)) if isinstance(node, ConcatNode) else res.modules[node.module].symbol


def _node_label_params(res: Resolved, name: str) -> str:
    node = res.design.instances[name]
    return ", ".join(f"{k}={v}" for k, v in node.params.items())


def node_dims(res: Resolved, name: str) -> tuple[int, int]:
    sym = symbol_of(res, name)
    if sym is not None:
        return sym.w, sym.h
    node = res.design.instances[name]
    pins = res.pins[name]
    ins = [p.name for p in pins.values() if p.direction == "input"]
    outs = [p.name for p in pins.values() if p.direction == "output"]
    params = _node_label_params(res, name)
    if isinstance(node, StubNode):
        ins, outs = ([pin_text(p, node.ports.get(p, "input")) for p in x] for x in (ins, outs))
    w, h = node_size(node.kind, name, node.module + (f" #({params})" if params else ""), ins, outs)
    return w, h


def _wire_weights(res: Resolved) -> dict[tuple[str, str], int]:
    w: dict[tuple[str, str], int] = {}
    for sink, src in res.sinks.items():
        inst = sink.rpartition(".")[0]
        if inst and isinstance(src.ref, PinRef) and src.ref.inst != inst:
            k = (src.ref.inst, inst)
            w[k] = w.get(k, 0) + 1
    return w


def layer_order(res: Resolved, names: list[str]) -> dict[str, int]:
    """Column of each node: longest path after removing feedback wires.

    Feedback is chosen with the Eades-Lin-Smyth heuristic, weighting each pair
    of nodes by the number of wires, so a stream's 4 forward wires win over its
    single ready wire going back.
    """
    weights = {k: v for k, v in _wire_weights(res).items() if k[0] in names and k[1] in names}
    rank = {n: i for i, n in enumerate(names)}
    remaining = set(names)
    head: list[str] = []
    tail: list[str] = []

    def w_in(n: str) -> int:
        return sum(v for (a, b), v in weights.items() if b == n and a in remaining and a != n)

    def w_out(n: str) -> int:
        return sum(v for (a, b), v in weights.items() if a == n and b in remaining and b != n)

    while remaining:
        changed = True
        while changed:
            changed = False
            for n in sorted(remaining, key=rank.__getitem__):
                if n in remaining and w_out(n) == 0 and w_in(n) > 0:
                    tail.insert(0, n)
                    remaining.discard(n)
                    changed = True
            for n in sorted(remaining, key=rank.__getitem__):
                if n in remaining and w_in(n) == 0:
                    head.append(n)
                    remaining.discard(n)
                    changed = True
        if remaining:
            n = max(sorted(remaining, key=rank.__getitem__), key=lambda m: w_out(m) - w_in(m))
            head.append(n)
            remaining.discard(n)
    order = head + tail
    pos = {n: i for i, n in enumerate(order)}
    layer: dict[str, int] = {}
    for n in order:
        preds = [a for (a, b) in weights if b == n and pos[a] < pos[n]]
        layer[n] = max((layer[p] + 1 for p in preds), default=0)
    return layer


def _clear(x: float, y: float, size: tuple[int, int], there: list[Box], gap: int) -> float:
    """y, or the next one further down where nothing is in the way."""
    w, h = size
    side = 60  # room for wires between blocks next to each other
    while hit := [b for b in there if x < b.right + side and b.x < x + w + side
                  and y < b.bottom + gap / 2 and b.y < y + h + gap / 2]:
        y = _snap(max(b.bottom for b in hit) + gap)
    return y


def auto_layout(res: Resolved, layout: Layout) -> tuple[Layout, Geometry]:
    """Fill in positions for everything that has none. Returns the full layout."""
    d = res.design
    lay = layout.model_copy(deep=True)
    # Drop entries for things that no longer exist.
    lay.nodes = {k: v for k, v in lay.nodes.items() if k in d.nodes}
    lay.ports = {k: v for k, v in lay.ports.items() if k in d.ports}
    const_sinks = {s for s, src in res.sinks.items() if isinstance(src.ref, Const)}
    lay.consts = {k: v for k, v in lay.consts.items() if k in const_sinks}
    labelled = label_sinks(res, lay)
    lay.labels = {k: v for k, v in lay.labels.items() if k in labelled}
    lay.wires = {k: v for k, v in lay.wires.items()
                 if k in res.sinks and k not in labelled and v.points}
    rules = lay.rules

    geo = Geometry()
    dims = {n: node_dims(res, n) for n in d.nodes}

    # -- nodes -----------------------------------------------------------------
    rel_y: dict[str, float] = {}  # pin centre relative to its node's top
    for n in d.nodes:
        rows = pin_rows(symbol_of(res, n), list(res.pins[n].values()))
        for pn, y in rows.items():
            rel_y[f"{n}.{pn}"] = y + PIN / 2

    placed = [n for n in d.nodes if n in lay.nodes]
    new = [n for n in d.nodes if n not in lay.nodes]
    if new:
        if placed:
            x0 = min(lay.nodes[n].x for n in placed)
            y0 = max(lay.nodes[n].y + dims[n][1] for n in placed) + 80
        else:
            x0, y0 = 300, 120
        there = [Box(lay.nodes[n].x, lay.nodes[n].y, *dims[n]) for n in placed]
        layers = layer_order(res, new)
        ncols = max(layers.values()) + 1
        col_w = [max((dims[n][0] for n in new if layers[n] == c), default=0) for c in range(ncols)]
        rank = {n: i for i, n in enumerate(new)}
        for c in range(ncols):
            col = [n for n in new if layers[n] == c]
            x = x0 + sum(col_w[:c]) + rules.column_gap * c
            # Put each node where most wires from already placed nodes come in straight.
            want: dict[str, float | None] = {}
            for n in col:
                votes: dict[float, int] = {}
                for p in res.pins[n].values():
                    src = res.sinks.get(f"{n}.{p.name}") if p.direction == "input" else None
                    if src is None or not isinstance(src.ref, PinRef) or src.ref.inst not in lay.nodes:
                        continue
                    y = lay.nodes[src.ref.inst].y + rel_y[src.ref.key] - rel_y[f"{n}.{p.name}"]
                    votes[y] = votes.get(y, 0) + 1
                want[n] = max(votes, key=lambda y: (votes[y], -y)) if votes else None
            cursor: float | None = None
            for n in sorted(col, key=lambda n: (want[n] is None, want[n] or 0.0, rank[n])):
                wy = want[n]
                y = (wy if wy is not None else (cursor if cursor is not None else y0))
                if cursor is not None:
                    y = max(y, cursor)
                y = _clear(_snap(x), _snap(y), dims[n], there, rules.row_gap)
                lay.nodes[n] = XY(x=_snap(x), y=_snap(y))
                cursor = _snap(y) + dims[n][1] + rules.row_gap
    for n in d.nodes:
        p = lay.nodes[n]
        w, h = dims[n]
        geo.nodes[n] = Box(p.x, p.y, w, h)
        for pi in res.pins[n].values():
            k = f"{n}.{pi.name}"
            px = p.x - PIN / 2 if pi.direction == "input" else p.x + w - PIN / 2
            geo.pins[k] = Box(px, p.y + rel_y[k] - PIN / 2, PIN, PIN)

    boxes = list(geo.nodes.values())
    min_x = min((b.x for b in boxes), default=300.0)
    max_r = max((b.right for b in boxes), default=600.0)
    max_b = max((b.bottom for b in boxes), default=200.0)

    def center_y(b: Box) -> float:
        return b.y + b.h / 2

    # -- ports -----------------------------------------------------------------
    # Inputs in one column at the far left, outputs in one at the far right, each
    # at the height of the pin it connects to. A column has a single width (the
    # longest name) so both edges line up; the gap to the blocks grows with the
    # number of ports, leaving a routing track for each.
    side: dict[str, list[str]] = {
        k: [p for p, port in d.ports.items() if port.dir == k] for k in ("input", "output")
    }
    side_w = {k: max((port_size(p)[0] for p in v), default=60) for k, v in side.items()}
    col_x = {
        "input": _snap(min_x - PORT_GAP - 10 * len(side["input"]) - side_w["input"]),
        "output": _snap(max_r + PORT_GAP + 10 * len(side["output"])),
    }
    port_rank = {p: i for i, p in enumerate(d.ports)}
    top_y = min((b.y for b in boxes), default=120.0) + HEADER
    for direction, names in side.items():
        # (wanted centre y, faces its pin directly, rank, name)
        wanted: list[tuple[float, bool, int, str]] = []
        reach: dict[str, float] = {}  # how far the port's wire has to go
        label_only: list[str] = []  # no wire: stacked above the others
        for pname in names:
            if pname in lay.ports:
                continue
            if rules.port_order == "yaml":
                wanted.append((top_y, True, port_rank[pname], pname))
                continue
            if direction == "input":
                pins = [s for s in res.fanout.get(pname, []) if s in geo.pins and s not in labelled]
                if not pins and res.fanout.get(pname):  # drawn only as net labels
                    label_only.append(pname)
                    continue
                near = any(geo.nodes[s.rpartition(".")[0]].x <= min_x for s in pins)
            else:
                if pname in labelled:  # drawn only as a net label
                    label_only.append(pname)
                    continue
                src = res.sinks.get(pname)
                pins = ([src.ref.key] if src is not None and isinstance(src.ref, PinRef)
                        and src.ref.key in geo.pins else [])
                near = any(geo.nodes[k.rpartition(".")[0]].right >= max_r for k in pins)
            ys = [center_y(geo.pins[k]) for k in pins]
            reach[pname] = min((abs(geo.pins[k].x - col_x[direction]) for k in pins), default=1e9)
            wanted.append((min(ys) if ys else max_b + 20, near, port_rank[pname], pname))
        # Ports facing their pin first (in a stack as tall as the pin pitch, so
        # they line up with the pins), then the others in the nearest free slot.
        taken = [lay.ports[p].y for p in names if p in lay.ports]
        last: float | None = None
        by_yaml = rules.port_order == "yaml"

        def order(w: tuple[float, bool, int, str]) -> tuple[float, int]:
            return (0.0, w[2]) if by_yaml else (w[0], w[2])

        for cy, _near, _r, pname in sorted((w for w in wanted if w[1]), key=order):
            y = cy - PORT_H / 2
            if last is not None:
                y = max(y, last + PITCH)
            last = y
            taken.append(y)
            lay.ports[pname] = XY(x=col_x[direction], y=num(y))
        # Of the others, the one with the shortest wire gets its slot first: a
        # port feeding a block far away needs a routed wire anyway.
        far = sorted((w for w in wanted if not w[1]), key=lambda w: (reach[w[3]], w[0], w[2]))
        for cy, _near, _r, pname in far:
            base = cy - PORT_H / 2
            y = base
            for k in range(1, 1000):
                if all(abs(y - t) >= PITCH for t in taken):
                    break
                y = base + (k + 1) // 2 * PITCH * (1 if k % 2 else -1)
            taken.append(y)
            lay.ports[pname] = XY(x=col_x[direction], y=num(y))
        top = min(taken, default=top_y - PORT_H / 2 + PITCH * len(label_only))
        for k, pname in enumerate(reversed(label_only)):
            lay.ports[pname] = XY(x=col_x[direction], y=num(top - PITCH * (k + 1)))
    lay.ports = {p: lay.ports[p] for p in d.ports}  # file order = YAML order
    lay.nodes = {n: lay.nodes[n] for n in d.nodes}
    for pname, port in d.ports.items():
        p = lay.ports[pname]
        geo.ports[pname] = Box(p.x, p.y, side_w[port.dir], PORT_H)

    # -- constants -------------------------------------------------------------
    for sink in res.sinks:
        src = res.sinks[sink]
        if not isinstance(src.ref, Const):
            continue
        w, h = const_size(src.ref.text)
        if sink not in lay.consts:
            target = geo.pins.get(sink) or geo.ports.get(sink)
            assert target is not None
            lay.consts[sink] = XY(x=_snap(target.x - 50 - w), y=num(center_y(target) - h / 2))
        c = lay.consts[sink]
        geo.consts[sink] = Box(c.x, c.y, w, h)

    # -- net labels: next to the pin (left of a sink, right of a driver) ----------
    for sink, (pname, on_output) in labelled.items():
        w, h = label_size(pname + res.sinks[sink].select)
        if sink not in lay.labels:
            if on_output:
                r = res.sinks[sink].ref
                assert isinstance(r, PinRef)
                pin = geo.pins[r.key]
                x = pin.right + LABEL_GAP
            else:
                pin = geo.pins.get(sink) or geo.ports[sink]
                x = pin.x - LABEL_GAP - w
            lay.labels[sink] = XY(x=num(x), y=num(center_y(pin) - h / 2))
        c = lay.labels[sink]
        geo.labels[sink] = Box(c.x, c.y, w, h)

    # -- title -----------------------------------------------------------------
    tw, th = title_size(len(d.parameters))
    if lay.title is None:
        all_boxes = (boxes + list(geo.ports.values()) + list(geo.consts.values())
                     + list(geo.labels.values()))
        x = min((b.x for b in all_boxes), default=0.0)
        y = min((b.y for b in all_boxes), default=0.0)
        lay.title = XY(x=_snap(x), y=_snap(y - th - 40))
    geo.title = Box(lay.title.x, lay.title.y, tw, th)
    return lay, geo


def export_drawio(res: Resolved, layout: Layout, old: str = "") -> tuple[str, Layout]:
    """Build the .drawio text. Also returns the layout with auto-placed entries. `old`: the
    diagram as it was; its routes stay where they still fit."""
    d = res.design
    lay, geo = auto_layout(res, layout)
    labelled = label_sinks(res, lay)

    mxfile = ET.Element("mxfile", {"host": "graphical-rtl", "type": "device"})
    diagram = ET.SubElement(mxfile, "diagram", {"id": f"grtl-{d.top}", "name": d.top})
    model, root = new_model(diagram)

    for text in lay.decorations:
        root.append(ET.fromstring(text))

    # -- title -----------------------------------------------------------------
    assert geo.title is not None
    attrs = {"grtl": "design", "top": d.top, "filelist": d.filelist, "symbols": d.symbols,
             "logic_modules": ", ".join(d.logic_modules)}
    label = "<b>%top%</b>"
    for k, v in d.parameters.items():
        attrs[f"param_{k}"] = str(v)
        label += f"<br>{k} = %param_{k}%"
    attrs.update(rule_attrs(lay.rules))
    attrs.update(sv_attrs(d.sv))
    # Which version of the YAML this diagram was made from (see sync: a copy of an
    # older diagram, still open in draw.io, must not overwrite newer YAML).
    attrs[STAMP_ATTR] = version_stamp(d, lay)
    add_object(root, "grtl:design", label, attrs, STYLE["design"], "1", geo.title)

    # -- ports -----------------------------------------------------------------
    for pname, port in d.ports.items():
        t = res.port_types.get(pname)
        style = _colored(STYLE["port_in" if port.dir == "input" else "port_out"],
                         color_of(lay.rules, pname), font=True)
        o = add_object(root, f"port:{pname}", "%name%",
                       {"grtl": "port", "name": pname, "dir": port.dir, "type": port.type or ""},
                       style, "1", geo.ports[pname], edits="name")
        if t is not None:
            o.set("tooltip", t.full_type)

    # -- nodes -----------------------------------------------------------------
    for iname, node in d.nodes.items():
        if isinstance(node, ConcatNode):
            add_concat(root, iname, geo.nodes[iname], bits_of(res, iname))
            continue
        m = res.modules[node.module]
        add_node(root, node.kind, iname, node.module,
                 {k: str(v) for k, v in node.params.items()}, [p.name for p in m.params],
                 node.unused, list(res.pins[iname].values()), geo.nodes[iname], m.symbol,
                 node.ports if isinstance(node, StubNode) else None)

    # -- constants -------------------------------------------------------------
    for sink, src in res.sinks.items():
        if isinstance(src.ref, Const):
            add_object(root, f"const:{sink}", "%value%", {"grtl": "const", "value": src.ref.text},
                       STYLE["const"], "1", geo.consts[sink], edits="value")

    # -- net labels ------------------------------------------------------------
    for sink, box in geo.labels.items():
        pname, on_output = labelled[sink]
        style = merge_style(STYLE["label"], STYLE["label_out"]) if on_output else STYLE["label"]
        style = _colored(style, color_of(lay.rules, pname), font=True)
        add_object(root, f"label:{sink}", "%name%", {"grtl": "label", "name": pname + res.sinks[sink].select},
                   style, "1", box, edits="name")

    # -- wires -----------------------------------------------------------------
    ends_of: dict[str, tuple[str, str]] = {}
    for sink, src in res.sinks.items():
        ends_of[sink] = _end_cells(sink, src, labelled)
    routes = route_wires(res, lay, geo, earlier_routes(old, lay.rules, ends_of))
    nets: dict[str, list[tuple[str, list[Point]]]] = {}
    colors: dict[str, str | None] = {}
    for sink, src in res.sinks.items():
        source, target = ends_of[sink]
        style = STYLE["wire"]
        if res.sink_type(sink).iface is not None:
            style = merge_style(style, STYLE["wire_if"])
        elif res.sink_type(sink).width > 1:
            style = merge_style(style, STYLE["wire_bus"])
        if src.invert:
            style = merge_style(style, STYLE["wire_inv"])
        style = _colored(style, color_of(lay.rules, driver_key(src), sink if "." not in sink else None))
        if sink in geo.labels:
            points = []
        elif sink in lay.wires:  # bends drawn by hand
            points = lay.wires[sink].points
        else:
            points = routes.get(sink, [])
            if points:  # tagged, so that an untouched automatic route is not saved
                style = merge_style(style, f"{ROUTE_TAG}={route_tag(points)};")
        if target.startswith("port:"):  # end at the edge, not inside the notch
            style = merge_style(style, "entryPerimeter=0;")
        if lay.rules.jumps:
            style = merge_style(style, "jumpStyle=arc;jumpSize=8;")
        c = ET.SubElement(root, "mxCell", {"id": f"wire:{sink}", "style": style, "edge": "1",
                                           "parent": "1", "source": source, "target": target})
        geometry(c, relative=True, points=points)
        ends, net = wire_ends(res, geo, sink), driver_key(src)
        if src.select and ends is not None and sink not in geo.labels:
            add_select(root, f"wire:{sink}", src.select, [ends[0], *points, ends[1]])
        if net is not None and ends is not None and sink not in geo.labels:
            path = [ends[0], *((float(x), float(y)) for x, y in points), ends[1]]
            nets.setdefault(net, []).append((f"wire:{sink}", path))
            colors.setdefault(net, color_of(lay.rules, net))
    if lay.rules.dots:
        add_dots(root, model, nets, colors)

    for text in lay.pages:
        mxfile.append(ET.fromstring(text))

    return to_text(mxfile), lay


def select_room(text: str) -> float:
    """How much of a wire a text takes, with the arrow head."""
    return 18 + len(text) * 6.5 if text else 0


def _end_cells(sink: str, src: Source, labelled: dict[str, tuple[str, bool]]) -> tuple[str, str]:
    """The cells that a wire is between."""
    r = src.ref
    if sink in labelled and not labelled[sink][1]:
        source = f"label:{sink}"
    elif isinstance(r, Const):
        source = f"const:{sink}"
    else:
        source = f"pin:{r.key}" if isinstance(r, PinRef) else f"port:{r.port}"
    target = f"pin:{sink}" if "." in sink else f"port:{sink}"
    return source, f"label:{sink}" if sink in labelled and labelled[sink][1] else target


def earlier_routes(text: str, rules: LayoutRules, ends: dict[str, tuple[str, str]]) -> dict[str, list[Point]]:
    """The automatic routes of a diagram: sink -> bends, for the wires that are between the
    same shapes now. None if it was drawn by other rules."""
    out: dict[str, list[Point]] = {}
    try:
        pages = read_pages(text) if text else []
        cells = read_cells(page_model(pages[0])) if pages else []
    except (ET.ParseError, ValueError):
        return out
    by_id = {c.id: c for c in cells}
    design = by_id.get("grtl:design")
    said = rule_attrs(rules)
    if design is None or any(design.attrs.get(f"rule_{k}") != said[f"rule_{k}"] for k in ("bend_cost", "cross_cost")):
        return out
    for sink, (source, target) in ends.items():
        c = by_id.get(f"wire:{sink}")
        if c is None or (c.source, c.target) != (source, target):
            continue
        if not c.points or c.style.get(ROUTE_TAG) == route_tag(c.points):
            out[sink] = c.points
    return out


def add_select(root: ET.Element, wire: str, text: str, path: Sequence[Point]) -> None:
    """The part of the signal that a wire carries, written on it close to the input."""
    length = sum(abs(x2 - x1) + abs(y2 - y1) for (x1, y1), (x2, y2) in zip(path, path[1:]))
    back = min(length / 2, select_room(text) / 2 + 4)
    c = ET.SubElement(root, "mxCell", {"id": wire.replace("wire:", "select:", 1), "value": text, "vertex": "1",
                                       "style": STYLE["select"], "connectable": "0", "parent": wire})
    ET.SubElement(c, "mxGeometry", {"x": fmt(1 - 2 * back / length if length else 0), "relative": "1",
                                    "as": "geometry"})


def pin_rows(sym: Symbol | None, pins: list[PortInfo]) -> dict[str, float]:
    """Top edge of each pin, relative to its block."""
    if sym is not None:
        return {p: float(y) for p, y in sym.rows}
    out: dict[str, float] = {}
    for k in ("input", "output"):
        out.update({p.name: pin_offset(i) for i, p in enumerate(x for x in pins if x.direction == k)})
    return out


def add_node(root: ET.Element, kind: str, iname: str, module: str, params: dict[str, str],
             param_names: list[str], unused: list[str], pins: list[PortInfo], box: Box,
             symbol: Symbol | None = None, stub: dict[str, str] | None = None) -> None:
    """A block / logic node with its pins (inputs left, outputs right). stub: the ports it
    declares; they are written on the pins, where they can be changed."""
    attrs = {"grtl": kind, "instance": iname, "module": module}
    for pn in param_names:
        attrs[f"param_{pn}"] = params.get(pn, "")
    if any(p.direction == "output" for p in pins):
        attrs["unused"] = ", ".join(unused)
    shown = ", ".join(f"{k}=%param_{k}%" for k, v in params.items() if v != "")
    if symbol is None:
        label = BLOCK_LABEL + (f" #({shown})" if shown else "") + (" (stub)" if stub is not None else "") + "</font>"
        style = STYLE[kind]
    else:
        label = symbol.label
        if shown and label.endswith(("%instance%", "%module%", "%module%</font>")):
            tail = "</font>" if label.endswith("</font>") else ""
            label = label.removesuffix(tail) + f" #({shown})" + tail
        style = merge_style(symbol.style, "connectable=0;" + LOCK)
    # Where only the name is shown, it can be typed on the shape.
    only_name = label == "%instance%"
    if only_name:
        style = merge_style(style, "editable=1;")
    add_object(root, f"node:{iname}", label, attrs, style, "1", box, edits="instance" if only_name else None)
    rows = pin_rows(symbol, pins)
    for pi in pins:
        x = -PIN / 2 if pi.direction == "input" else box.w - PIN / 2
        style = STYLE["pin_in" if pi.direction == "input" else "pin_out"]
        if pi.iface is not None:
            style = merge_style(style, STYLE["pin_if"])
        if pi.name in unused:
            style = merge_style(style, STYLE["pin_unused"])
        if symbol is not None and pi.name in symbol.hidden:
            style = merge_style(style, "noLabel=1;")
        if stub is not None:
            style = merge_style(style, STYLE["pin_stub"])
        o = add_object(root, f"pin:{iname}.{pi.name}", "%port%",
                       {"grtl": "pin", "port": pin_text(pi.name, stub.get(pi.name, "input")) if stub else pi.name,
                        "dir": pi.direction},
                       style, f"node:{iname}", Box(x, rows.get(pi.name, pin_offset(0)), PIN, PIN),
                       edits="port" if stub is not None else None)
        o.set("tooltip", pi.full_type)


def wire_ends(res: Resolved, geo: Geometry, sink: str) -> tuple[Point, Point] | None:
    """Connection points (driver right edge, sink left edge) of a wire."""
    def mid(b: Box, right: bool) -> Point:
        return (b.right if right else b.x, b.y + b.h / 2)

    r = res.sinks[sink].ref
    label = geo.labels.get(sink)
    if label is not None and not isinstance(r, PinRef):
        sb = label
    elif isinstance(r, PinRef):
        sb = geo.pins.get(r.key)
    elif isinstance(r, PortRef):
        sb = geo.ports.get(r.port)
    else:
        sb = geo.consts.get(sink)
    db = geo.pins.get(sink) if "." in sink else geo.ports.get(sink)
    if label is not None and isinstance(r, PinRef):
        db = label
    if sb is None or db is None:
        return None
    return mid(sb, True), mid(db, False)


def route_wires(res: Resolved, lay: Layout, geo: Geometry,
                earlier: dict[str, list[Point]] | None = None) -> dict[str, list[Point]]:
    """Automatic bends for every wire that has none drawn by hand."""
    def grow(b: Box, m: float) -> Box:
        return Box(b.x - m, b.y - m, b.w + 2 * m, b.h + 2 * m)

    obstacles = [grow(b, 10) for b in geo.nodes.values()]
    small = list(geo.ports.values()) + list(geo.consts.values()) + list(geo.labels.values())
    obstacles += [grow(b, 5) for b in small]
    if geo.title is not None:
        obstacles.append(grow(geo.title, 5))
    wires: list[Wire] = []
    fixed: list[tuple[str, list[Point]]] = []
    for sink, src in res.sinks.items():
        ends = wire_ends(res, geo, sink)
        if ends is None or sink in geo.labels:
            continue
        net = driver_key(src) or f"const:{sink}"
        if sink in lay.wires:
            fixed.append((net, [ends[0], *lay.wires[sink].points, ends[1]]))
        else:
            wires.append(Wire(sink, net, ends[0], ends[1], select_room(src.select)))
    # Keep wires between the port columns: going round behind a column of ports
    # reads worse than crossing a wire.
    ports = list(geo.ports.values())
    xlim = (min(b.x for b in ports), max(b.right for b in ports)) if ports else None
    return route_all(obstacles, wires, fixed, lay.rules.bend_cost, lay.rules.cross_cost, xlim, earlier)


def label_sinks(res: Resolved, lay: Layout) -> dict[str, tuple[str, bool]]:
    """Wires drawn as a net label: sink -> (port name, label sits on an output).

    Input port: the label stands left of the pin it drives. Output port: the
    label stands right of the pin driving it. A wire gets a label if the layout
    already has one for it (drawn in draw.io) or if the port matches
    `rules.net_labels`.
    """
    def wanted(sink: str, port: str) -> bool:
        return sink in lay.labels or any(fnmatch.fnmatchcase(port, p) for p in lay.rules.net_labels)

    out: dict[str, tuple[str, bool]] = {}
    for sink, src in res.sinks.items():
        r = src.ref
        if isinstance(r, PortRef):
            if wanted(sink, r.port):
                out[sink] = (r.port, False)
        elif isinstance(r, PinRef) and "." not in sink and not src.select and wanted(sink, sink):
            out[sink] = (sink, True)
    return out


def rule_attrs(rules: LayoutRules) -> dict[str, str]:
    """Layout rules as attributes of the title box (editable with Edit Data)."""
    out: dict[str, str] = {}
    for k in RULE_FIELDS:
        v: object = getattr(rules, k)
        if isinstance(v, list):
            text = ", ".join(str(x) for x in cast(list[object], v))
        elif isinstance(v, dict):
            text = ", ".join(f"{a}={b}" for a, b in cast(dict[str, str], v).items())
        elif isinstance(v, bool):
            text = "true" if v else "false"
        else:
            text = str(v)
        out[f"rule_{k}"] = text
    return out


def color_of(rules: LayoutRules, *names: str | None) -> str | None:
    """Colour of the first rule matching any of the names (port / driving pin)."""
    for pat, color in rules.colors.items():
        if any(n is not None and fnmatch.fnmatchcase(n, pat) for n in names):
            return color
    return None


def _colored(style: str, color: str | None, font: bool = False) -> str:
    if color is None:
        return style
    return merge_style(style, f"strokeColor={color};" + (f"fontColor={color};" if font else ""))


def version_stamp(design: Design, layout: Layout) -> str:
    """Fingerprint of the YAML content a diagram is exported from."""
    data = json.dumps([design_to_data(design), layout_to_data(layout)], sort_keys=True)
    return hashlib.sha1(data.encode()).hexdigest()[:12]


def sv_attrs(style: SvStyle) -> dict[str, str]:
    """SV formatting settings as attributes of the title box (kept through draw.io)."""
    out: dict[str, str] = {}
    for k in SV_FIELDS:
        v: object = getattr(style, k)
        if isinstance(v, list):
            text = "\n".join(str(x) for x in cast(list[object], v))
        elif isinstance(v, bool):
            text = "true" if v else "false"
        else:
            text = str(v)
        out[f"sv_{k}"] = text
    return out

"""Differences between two versions of a design, for review.

`diff_designs` compares connection files (not the layout). `annotate` marks the
changes on an exported diagram: added things green, changed orange, and removed
wires as red dashed lines (removed blocks and ports are listed in a box).
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from dataclasses import dataclass
from typing import Literal

from .drawio import Box, add_object, merge_style
from .schema import AnyNode, ConcatNode, Design, PinRef, PortRef, StubNode, parse_source, sink_of

Op = Literal["add", "remove", "change"]

ADD = "#2e9e44"
CHANGE = "#e08a00"
REMOVE = "#d62728"


@dataclass(frozen=True)
class Change:
    op: Op
    kind: str  # parameter | port | node | wire
    key: str
    old: str | None = None
    new: str | None = None

    def __str__(self) -> str:
        mark = {"add": "+", "remove": "-", "change": "~"}[self.op]
        if self.op == "add":
            return f"{mark} {self.kind} {self.key}" + (f": {self.new}" if self.new else "")
        if self.op == "remove":
            return f"{mark} {self.kind} {self.key}" + (f" (was {self.old})" if self.old else "")
        return f"{mark} {self.kind} {self.key}: {self.old} -> {self.new}"


def _node_desc(n: AnyNode) -> str:
    if isinstance(n, ConcatNode):
        return f"concat of {len(n.inputs)}"
    params = ", ".join(f"{k}={v}" for k, v in n.params.items())
    return f"{n.kind} {n.module}" + (f" #({params})" if params else "")


def _sources(d: Design) -> dict[str, str]:
    out: dict[str, str] = {}
    for name, p in d.ports.items():
        if p.dir == "output" and p.from_ is not None:
            out[name] = p.from_
    for inst, n in d.nodes.items():
        for port, src in n.connect.items():
            out[sink_of(inst, port)] = src
    return out


def diff_designs(old: Design, new: Design) -> list[Change]:
    """What changed from `old` to `new` (connections, not layout)."""
    out: list[Change] = []
    for k in sorted(set(old.parameters) | set(new.parameters)):
        a, b = old.parameters.get(k), new.parameters.get(k)
        if a is None:
            out.append(Change("add", "parameter", k, new=str(b)))
        elif b is None:
            out.append(Change("remove", "parameter", k, old=str(a)))
        elif a != b:
            out.append(Change("change", "parameter", k, str(a), str(b)))

    for k in [*old.ports, *(p for p in new.ports if p not in old.ports)]:
        a, b = old.ports.get(k), new.ports.get(k)
        if a is None and b is not None:
            out.append(Change("add", "port", k, new=b.dir + (f" {b.type}" if b.type else "")))
        elif b is None and a is not None:
            out.append(Change("remove", "port", k, old=a.dir))
        elif a is not None and b is not None and (a.dir, a.type) != (b.dir, b.type):
            out.append(Change("change", "port", k, f"{a.dir} {a.type or ''}".strip(),
                              f"{b.dir} {b.type or ''}".strip()))

    for k in [*old.nodes, *(n for n in new.nodes if n not in old.nodes)]:
        a, b = old.nodes.get(k), new.nodes.get(k)
        if a is None and b is not None:
            out.append(Change("add", "node", k, new=_node_desc(b)))
        elif b is None and a is not None:
            out.append(Change("remove", "node", k, old=_node_desc(a)))
        elif a is not None and b is not None:
            if isinstance(a, ConcatNode) or isinstance(b, ConcatNode):
                if _node_desc(a) != _node_desc(b):
                    out.append(Change("change", "node", k, _node_desc(a), _node_desc(b)))
                continue
            if (a.kind, a.module, a.params) != (b.kind, b.module, b.params):
                out.append(Change("change", "node", k, _node_desc(a), _node_desc(b)))
            if isinstance(a, StubNode) and isinstance(b, StubNode) and a.ports != b.ports:
                for port in [*a.ports, *(x for x in b.ports if x not in a.ports)]:
                    x, y = a.ports.get(port), b.ports.get(port)
                    if x != y:
                        out.append(Change("change", "node", f"{k} port {port}", x or "-", y or "-"))
            if sorted(a.unused) != sorted(b.unused):
                out.append(Change("change", "node", f"{k} unused", ", ".join(a.unused) or "-",
                                  ", ".join(b.unused) or "-"))

    # Wires, keyed by sink. Wires of added/removed blocks are covered by the block.
    sa, sb = _sources(old), _sources(new)
    gone = set(old.nodes) - set(new.nodes)
    born = set(new.nodes) - set(old.nodes)
    for sink in [*sa, *(s for s in sb if s not in sa)]:
        inst = sink.rpartition(".")[0]
        if inst in gone or inst in born:
            continue
        a, b = sa.get(sink), sb.get(sink)
        if a is None and b is not None:
            out.append(Change("add", "wire", sink, new=b))
        elif b is None and a is not None:
            out.append(Change("remove", "wire", sink, old=a))
        elif a != b:
            out.append(Change("change", "wire", sink, a, b))
    return out


# ---------------------------------------------------------------------------
# Marking changes on a diagram
# ---------------------------------------------------------------------------


def _driver_cell(src_text: str, d: Design) -> str | None:
    """Cell id of what drives a wire (None for constants)."""
    try:
        r = parse_source(src_text, d.ports).ref
    except ValueError:
        return None
    if isinstance(r, PinRef):
        return f"pin:{r.key}"
    if isinstance(r, PortRef):
        return f"port:{r.port}"
    return None


def annotate(drawio_text: str, old: Design, new: Design, changes: list[Change],
             title: str, anchor: tuple[float, float]) -> str:
    """Return the exported diagram of `new` with the changes marked on it."""
    root = ET.fromstring(drawio_text)
    cells = root.find("diagram/mxGraphModel/root")
    assert cells is not None
    by_id: dict[str, ET.Element] = {}
    for e in cells:
        cid = e.get("id")
        if cid:
            by_id[cid] = e

    def mark(cid: str, color: str, width: int = 3) -> None:
        e = by_id.get(cid)
        if e is None:
            return
        mx = e if e.tag == "mxCell" else e.find("mxCell")
        if mx is None:
            return
        mx.set("style", merge_style(mx.get("style", ""), f"strokeColor={color};strokeWidth={width};"))

    def mark_wire(sink: str, color: str) -> None:
        for prefix in ("wire:", "label:", "const:"):
            mark(prefix + sink, color)

    sources_new = _sources(new)
    born = {c.key for c in changes if c.kind == "node" and c.op == "add"}
    for c in changes:
        if c.kind == "node" and c.op == "change":
            mark(f"node:{c.key.split(' ')[0]}", CHANGE)
        elif c.kind == "node" and c.op == "add":
            mark(f"node:{c.key}", ADD)
        elif c.kind == "port" and c.op in ("add", "change"):
            mark(f"port:{c.key}", ADD if c.op == "add" else CHANGE)
        elif c.kind == "wire" and c.op in ("add", "change"):
            mark_wire(c.key, ADD if c.op == "add" else CHANGE)
        elif c.kind == "parameter":
            mark("grtl:design", CHANGE)
    # Every wire into or out of a new block is new too.
    for sink, src in sources_new.items():
        inst = sink.rpartition(".")[0]
        drv = _driver_cell(src, new) or ""
        if inst in born or any(drv.startswith(f"pin:{b}.") for b in born):
            mark_wire(sink, ADD)

    # Removed (or replaced) wires: a red dashed line from the old driver, when
    # both ends are still in the diagram.
    for c in changes:
        if c.kind != "wire" or c.op not in ("remove", "change") or c.old is None:
            continue
        drv = _driver_cell(c.old, old)
        dst = f"pin:{c.key}" if "." in c.key else f"port:{c.key}"
        if drv is None or drv not in by_id or dst not in by_id:
            continue
        ghost = ET.SubElement(cells, "mxCell", {
            "id": f"diff:removed:{c.key}",
            "style": f"edgeStyle=orthogonalEdgeStyle;rounded=0;html=1;dashed=1;"
                     f"strokeColor={REMOVE};strokeWidth=2;endArrow=cross;endSize=6;"
                     "exitX=1;exitY=0.5;entryX=0;entryY=0.5;",
            "edge": "1", "parent": "1", "source": drv, "target": dst})
        ET.SubElement(ghost, "mxGeometry", {"relative": "1", "as": "geometry"})

    # Legend and the things that are gone.
    removed = [c for c in changes if c.op == "remove" and c.kind in ("node", "port", "parameter")]
    lines = [f"<b>{title}</b>",
             f'<font color="{ADD}">■ added</font>  <font color="{CHANGE}">■ changed</font>  '
             f'<font color="{REMOVE}">┅ removed wire</font>']
    lines += [f'<font color="{REMOVE}">- {c.kind} {c.key}'
              + (f" ({c.old})" if c.old else "") + "</font>" for c in removed]
    if not changes:
        lines.append("no changes")
    x, y = anchor
    add_object(cells, "diff:legend", "<br>".join(lines), {},
               "text;html=1;align=left;verticalAlign=top;fontSize=12;"
               "strokeColor=#999999;fillColor=#ffffff;spacingLeft=4;spacingRight=4;",
               "1", Box(x, y, max(420, 8 * len(title) + 20), 12 + 20 * len(lines)))
    ET.indent(root, space="  ")
    return ET.tostring(root, encoding="unicode") + "\n"


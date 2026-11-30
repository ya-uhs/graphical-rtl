"""draw.io -> YAML.

Nothing ambiguous is guessed. These are errors, reported with the draw.io cell
ids involved: floating wires, wires to shapes without attributes, shapes with
missing attributes, unconnected pins, width mismatches, pins driven twice. Lines
attached only to shapes without attributes are decorations, with a warning.
Shapes that are not part of the circuit (text, frames ...) are kept verbatim as
decorations in the layout file.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast

from pydantic import ValidationError

from .check import DesignError, resolve
from .concat import inputs_of
from .drawio import INVERT_MARK, ROUTE_TAG, STAMP_ATTR, Cell, page_model, plain, raw, read_cells, read_pages, split_list
from .schema import (
    CONCAT_OUT,
    NODE_KINDS,
    RULE_FIELDS,
    SV_FIELDS,
    XY,
    AnyNode,
    BlockNode,
    ConcatNode,
    Design,
    Layout,
    LayoutRules,
    LogicNode,
    StubNode,
    SvStyle,
    TopPort,
    WireLayout,
    canon_param_value,
    num,
    parse_const,
    parse_select,
    sink_of,
    split_select,
)
from .route import route_tag
from .standard import standard_hint
from .stubs import Stub, parse_pin, stub_sv
from .symbols import load_symbols
from .svlib import SvError, SvLibrary
from .tray import LAYER_ID, tray_members


class ImportFailed(Exception):
    def __init__(self, messages: list[str]):
        super().__init__("\n".join(messages))
        self.messages = messages


@dataclass
class Imported:
    design: Design
    layout: Layout
    # Validation result of the imported design (for callers that need it).
    cells: dict[str, list[str]] = field(default_factory=dict[str, list[str]])
    # Export stamp on the title box: the YAML version the diagram was made from.
    stamp: str | None = None
    # Things that are legal but look like a mistake.
    warnings: list[str] = field(default_factory=list[str])


@dataclass(frozen=True)
class _End:
    kind: str  # pin | port | const | block | deco | float | other
    name: str = ""  # sink/driver text ("u_x.a", "clk", const value)
    direction: str = ""  # pin/port: input | output | inout
    cell: str = ""
    select: str = ""  # label: the part of the port

    @property
    def is_driver(self) -> bool:
        return (
            (self.kind == "pin" and self.direction == "output")
            or (self.kind == "port" and self.direction == "input")
            or self.kind == "const"
            or (self.kind == "label" and self.direction != "output")
        )

    @property
    def is_sink(self) -> bool:
        return (
            (self.kind == "pin" and self.direction == "input")
            or (self.kind == "port" and self.direction == "output")
            or (self.kind == "label" and self.direction == "output")
        )


SEMANTIC = ("design", "pin", "stale", "port", "const", "label") + NODE_KINDS


def _describe(c: Cell | None) -> str:
    """What to call a shape that is not a part: its text, or what it is drawn as."""
    if c is None:
        return ""
    if plain(c.label):
        return f"'{plain(c.label)}'"
    return c.style.get("operation") or c.style.get("shape", "").rpartition(".")[2]


def load_library(base_dir: Path, filelist: str, symbols: str = "") -> SvLibrary:
    return SvLibrary.load(base_dir, filelist, load_symbols(base_dir, symbols))


@dataclass
class _Stubs:
    pins: dict[str, str] = field(default_factory=dict[str, str])  # pin cell -> port name
    bad: set[str] = field(default_factory=set[str])  # pin cells that say something else
    by_cell: dict[str, dict[str, str]] = field(default_factory=dict[str, dict[str, str]])
    by_module: dict[str, tuple[dict[str, str], dict[str, int | str]]] = field(
        default_factory=dict[str, tuple[dict[str, str], dict[str, int | str]]])


def _read_stubs(cells: list[Cell], bad: Callable[..., None]) -> _Stubs:
    """What the stubs of a diagram declare (inputs, then outputs, each from the top)."""
    out = _Stubs()
    for c in cells:
        if c.grtl != "stub":
            continue
        ports: dict[str, str] = {}
        pins = [p for p in cells if p.parent == c.id and p.grtl == "pin"]
        pins.sort(key=lambda p: (p.attrs.get("dir") == "output", p.box.y if p.box is not None else 0))
        for p in pins:
            try:
                name, decl = parse_pin(plain(p.attrs.get("port", "")), p.attrs.get("dir", "input"))
            except ValueError as e:
                bad(f"{plain(c.attrs.get('instance', ''))}: {e}", p.id)
                out.bad.add(p.id)
                continue
            out.pins[p.id] = name
            ports.setdefault(name, decl)
        out.by_cell[c.id] = ports
        params = {k[6:]: canon_param_value(v.strip()) for k, v in c.attrs.items()
                  if k.startswith("param_") and v.strip()}
        out.by_module.setdefault(plain(c.attrs.get("module", "")), (ports, params))
    return out


@dataclass
class _Joined:
    # (wire at the sink, driver, inverted, sink)
    wires: list[tuple[Cell, _End, bool, _End]] = field(default_factory=list[tuple[Cell, _End, bool, _End]])
    used: set[str] = field(default_factory=set[str])  # junctions and wires dealt with here
    driven: dict[str, list[str]] = field(default_factory=dict[str, list[str]])  # driver cell -> wires to sinks


def _join(cells: list[Cell], joints: set[str], ends: dict[str, _End], bad: Callable[..., None],
          blamed: set[str]) -> _Joined:
    """Wires that meet in junctions (draw.io's waypoints): one driver, any number of sinks."""
    out = _Joined()
    edges = [e for e in cells if e.edge and {e.source, e.target} & joints]
    # Nets: junctions that are wired together.
    net = {j: j for j in joints}

    def root(j: str) -> str:
        while net[j] != j:
            j = net[j]
        return j

    for e in edges:
        if e.source in joints and e.target in joints:
            net[root(e.source)] = root(e.target)
    groups: dict[str, list[Cell]] = {}
    for e in edges:
        groups.setdefault(root(next(x for x in (e.source, e.target) if x in joints)), []).append(e)
    for j, es in groups.items():
        members = {x for x in joints if root(x) == j}
        touched = [(e, side) for e in es for side in ("source", "target") if getattr(e, side) not in joints]
        if not any(getattr(e, side) in ends for e, side in touched):
            continue  # not connected to the circuit: a drawing
        out.used |= members | {e.id for e in es}
        drivers: list[tuple[Cell, _End, bool]] = []
        sinks: list[tuple[Cell, _End, bool]] = []
        fine = True
        for e, side in touched:
            cid = cast(str | None, getattr(e, side))
            end = ends.get(cid or "")
            if end is not None and end.kind == "other":
                fine = False
                continue
            if end is None or not (end.is_driver or end.is_sink):
                what = ("floating wire: one end is not attached to a pin/port/constant" if not cid
                        else f"wire is attached to the body of '{end.name}', not to a pin"
                        if end is not None and end.kind == "block"
                        else "wire at a junction connects to a shape that is not a pin, port or constant")
                bad(what, e.id, cid or "")
                fine = False
                continue
            here = e.style.get("endArrow", "classic") if side == "target" else e.style.get("startArrow", "none")
            there = e.style.get("startArrow", "none") if side == "target" else e.style.get("endArrow", "classic")
            (drivers if end.is_driver else sinks).append((e, end, here == INVERT_MARK))
            if there == INVERT_MARK or (end.is_driver and here == INVERT_MARK):
                bad("inversion bubble must be on the input (sink) end of the wire", e.id)
                fine = False
        for e in es:
            if e.source in joints and e.target in joints and INVERT_MARK in (
                    e.style.get("endArrow"), e.style.get("startArrow")):
                bad("inversion bubble must be on the input (sink) end of the wire", e.id)
                fine = False
        ids = sorted(members)
        if fine and len(drivers) != 1:
            names = ", ".join(d.name for _, d, _ in drivers)
            bad("a junction needs one driver" + (f", not {len(drivers)}: {names}" if drivers else ": it has none"),
                *ids)
            fine = False
        if fine and not sinks:
            bad("a junction that drives nothing", *ids)
            fine = False
        if not fine:
            blamed.update(getattr(e, side) or "" for e, side in touched)
            continue
        _e, driver, _ = drivers[0]
        if driver.kind == "const" and any(inv for _, _, inv in sinks):
            bad("constants cannot be inverted: change the value instead", *ids)
            continue
        out.wires += [(e, driver, inv, sink) for e, sink, inv in sinks]
        if driver.kind in ("const", "label"):
            out.driven.setdefault(driver.cell, []).extend(e.id for e, _, _ in sinks)
    return out


def import_drawio(text: str, base_dir: Path, lib: SvLibrary | None = None) -> Imported:
    errors: list[str] = []
    warnings: list[str] = []
    # Shapes already reported (or wired to one that is): "not connected" would only
    # be a consequence.
    blamed: set[str] = set()

    def bad(msg: str, *cells: str) -> None:
        ids = ", ".join(c for c in cells if c)
        errors.append(f"{msg}  [cell: {ids}]" if ids else msg)

    try:
        pages = read_pages(text)
        if not pages:
            raise ImportFailed(["the file has no pages"])
        cells = read_cells(page_model(pages[0]))
    except (ET.ParseError, ValueError) as e:
        raise ImportFailed([f"cannot read draw.io file: {e}"]) from e

    tray = tray_members(cells)  # parts to copy from: not in the circuit
    tray_shapes = {c.id for c in cells if c.id in tray and c.vertex}
    cells = [c for c in cells if c.id not in tray and c.grtl != "dot"]  # dots follow from the wires
    by_id = {c.id: c for c in cells}
    root_ids = {c.id for c in cells if c.parent is None}
    layer_ids = [c.id for c in cells if c.parent in root_ids and not c.vertex and not c.edge]
    first_layer = layer_ids[0] if layer_ids else "1"

    def abs_xy(c: Cell) -> tuple[float, float]:
        assert c.box is not None
        x, y = c.box.x, c.box.y
        p = by_id.get(c.parent or "")
        while p is not None and p.vertex and p.box is not None:
            x, y = x + p.box.x, y + p.box.y
            p = by_id.get(p.parent or "")
        return x, y

    def offset_of(parent: str | None) -> tuple[float, float]:
        p = by_id.get(parent or "")
        if p is None or not p.vertex or p.box is None:
            return 0.0, 0.0
        return abs_xy(p)

    for c in cells:
        if c.grtl is not None and c.grtl not in SEMANTIC:
            bad(f"unknown grtl kind '{c.grtl}'", c.id)

    # -- design (title) shape --------------------------------------------------
    designs = [c for c in cells if c.grtl == "design"]
    if len(designs) != 1:
        raise ImportFailed(
            ["no design shape (grtl=design: top, filelist) on the first page"]
            if not designs
            else [f"more than one design shape  [cell: {', '.join(c.id for c in designs)}]"]
        )
    dc = designs[0]
    top = dc.attrs.get("top", "").strip()
    filelist = dc.attrs.get("filelist", "").strip()
    symbols = dc.attrs.get("symbols", "").strip()
    if not top:
        raise ImportFailed([f"design shape needs a 'top' attribute  [cell: {dc.id}]"])
    parameters: dict[str, int] = {}
    for k, v in dc.attrs.items():
        if k.startswith("param_") and v.strip():
            pv = canon_param_value(v)
            if not isinstance(pv, int):
                bad(f"top parameter {k[6:]}: '{v}' is not an integer", dc.id)
                continue
            parameters[k[6:]] = pv
    rules = _read_rules(dc, bad)
    sv_style = _read_sv(dc, bad)
    if lib is None:
        try:
            lib = load_library(base_dir, filelist, symbols)
        except SvError as e:
            raise ImportFailed([str(e)]) from e
    stubs = _read_stubs(cells, bad)
    lib = lib.with_stubs({m: stub_sv(Stub(m, ports, params)) for m, (ports, params) in stubs.by_module.items()})
    mods = lib.modules

    # -- blocks and pins ---------------------------------------------------------
    node_cell: dict[str, str] = {}  # inst -> cell id
    inst_of_cell: dict[str, str] = {}
    node_raw: dict[str, tuple[str, str, dict[str, int | str], list[str]]] = {}
    for c in cells:
        if c.grtl not in NODE_KINDS:
            continue
        inst = plain(c.attrs.get("instance", ""))
        module = c.attrs.get("module", "").strip()
        if c.grtl == "stub":
            module = plain(module)
        if not inst or not (module or c.grtl == "concat"):
            bad(f"{c.grtl} shape without 'instance' or 'module' attribute", c.id)
            continue
        if inst in node_cell:
            bad(f"instance name '{inst}' is used by two shapes (rename one: Edit Data, Ctrl/Cmd+M)",
                node_cell[inst], c.id)
            blamed.add(c.id)
            continue
        if c.box is None:
            bad(f"{inst}: shape has no geometry", c.id)
            continue
        node_cell[inst] = c.id
        inst_of_cell[c.id] = inst
        params = {
            k[6:]: canon_param_value(v.strip())
            for k, v in c.attrs.items()
            if k.startswith("param_") and v.strip()
        }
        node_raw[inst] = (c.grtl, module, params, split_list(c.attrs.get("unused", "")))

    concat_pins: dict[str, str] = {}  # pin cell -> in1, in2, ... (from the top)
    concat_size: dict[str, int] = {}
    for c in cells:
        if c.grtl != "concat" or c.id not in inst_of_cell:
            continue
        pins = inputs_of(cells, c.id)
        concat_size[inst_of_cell[c.id]] = len(pins)
        for i, p in enumerate(pins):
            concat_pins[p.id] = f"in{i + 1}"
            before = pins[i - 1].box if i else None
            if p.box is not None and before is not None and p.box.y == before.y:
                bad(f"{inst_of_cell[c.id]}: two inputs at the same height: which one is the higher?",
                    pins[i - 1].id, p.id)

    pin_cell: dict[str, str] = {}  # "inst.port" -> cell id
    ends: dict[str, _End] = {}  # cell id -> what a wire attached to it means
    for c in cells:
        if c.grtl != "pin":
            continue
        inst = inst_of_cell.get(c.parent or "")
        if c.id in stubs.bad:
            ends[c.id] = _End("other", cell=c.id)
            continue
        if inst is None:
            if c.parent in blamed:
                ends[c.id] = _End("other", cell=c.id)
            else:
                bad("pin is not inside a block (drop it on the stub or concat it belongs to)", c.id)
            continue
        if inst in concat_size:
            key = f"{inst}.{concat_pins.get(c.id, CONCAT_OUT)}"
            if key in pin_cell:
                bad(f"{inst}: a concat has one output", pin_cell[key], c.id)
                continue
            pin_cell[key] = c.id
            ends[c.id] = _End("pin", key, "input" if c.id in concat_pins else "output", c.id)
            continue
        port = stubs.pins.get(c.id) or c.attrs.get("port", "").strip()
        if not port:
            bad(f"{inst}: pin without 'port' attribute", c.id)
            continue
        key = f"{inst}.{port}"
        if key in pin_cell:
            bad(f"{key}: two pins for the same port", pin_cell[key], c.id)
            continue
        pin_cell[key] = c.id
        module = node_raw[inst][1]
        m = mods.get(module)
        if m is None:
            ends[c.id] = _End("other", cell=c.id)  # module error is reported by validation
            continue
        pi = m.port(port)
        if pi is None:
            bad(f"{key}: module '{module}' has no port '{port}' (stale pin?)", c.id)
            ends[c.id] = _End("other", cell=c.id)
            continue
        ends[c.id] = _End("pin", key, pi.direction, c.id)

    for c in cells:
        if c.grtl == "stale":  # a port the module lost (see refresh.py)
            inst = inst_of_cell.get(c.parent or "")
            name = f"{inst}.{c.attrs.get('port', '').strip()}"
            ends[c.id] = _End("stale" if inst else "other", name, cell=c.id)

    for c in cells:
        if c.id in inst_of_cell:
            ends[c.id] = _End("block", inst_of_cell[c.id], cell=c.id)

    # -- ports and constants -----------------------------------------------------
    port_cell: dict[str, str] = {}
    port_raw: dict[str, tuple[str, str | None]] = {}
    for c in cells:
        if c.grtl != "port":
            continue
        name = plain(c.attrs.get("name", ""))
        direction = c.attrs.get("dir", "").strip()
        if not name:
            bad("port shape without 'name' attribute", c.id)
            ends[c.id] = _End("other", cell=c.id)
            continue
        if direction not in ("input", "output"):
            bad(f"port '{name}': dir must be input or output (got '{direction}')", c.id)
            ends[c.id] = _End("other", cell=c.id)
            continue
        if name in port_cell:
            bad(f"port '{name}' appears twice (double click one to rename it)", port_cell[name], c.id)
            ends[c.id] = _End("other", cell=c.id)
            continue
        port_cell[name] = c.id
        port_raw[name] = (direction, c.attrs.get("type", "").strip() or None)
        ends[c.id] = _End("port", name, direction, c.id)

    const_cells: list[Cell] = []
    for c in cells:
        if c.grtl != "const":
            continue
        value = plain(c.attrs.get("value", ""))
        if parse_const(value) is None:
            bad(f"constant '{value}': expected a sized literal (8'hFF), '0, '1 or pkg::NAME", c.id)
            ends[c.id] = _End("other", cell=c.id)
            continue
        const_cells.append(c)
        ends[c.id] = _End("const", value, cell=c.id)

    # Net labels: a top-level input drawn next to the pin it drives. Whether the
    # name is an input port is checked with the rest of the design.
    for c in cells:
        if c.grtl != "label":
            continue
        name = plain(c.attrs.get("name", ""))
        if not name:
            bad("net label without 'name' attribute", c.id)
            ends[c.id] = _End("other", cell=c.id)
            continue
        try:
            name, select = split_select(name)
        except ValueError as e:
            bad(f"net label '{name}': {e}", c.id)
            ends[c.id] = _End("other", cell=c.id)
            continue
        const_cells.append(c)
        # A label naming an output port stands for that port as a sink.
        direction = "output" if port_raw.get(name, ("", None))[0] == "output" else ""
        if direction and select:
            bad(f"net label '{name}{select}': only a whole output port can be driven", c.id)
        ends[c.id] = _End("label", name, direction, c.id, select)

    for cid in tray_shapes:
        ends[cid] = _End("tray", cell=cid)

    # -- texts on wires ------------------------------------------------------------
    texts: dict[str, list[Cell]] = {}
    for c in cells:
        p = by_id.get(c.parent or "")
        if c.vertex and c.grtl is None and p is not None and p.edge:
            texts.setdefault(p.id, []).append(c)

    def select_of(e: Cell) -> str:
        """The part of the signal that is written on a wire."""
        said = [(x.id, t) for x in [e, *texts.get(e.id, [])] if (t := plain(x.label))]
        if len(said) > 1:
            bad(f"more than one text on a wire: {', '.join(t for _, t in said)}", *(i for i, _ in said))
        if not said:
            return ""
        try:
            return parse_select(said[0][1])
        except ValueError as err:
            bad(f"text on a wire: {err}. Move notes off the wire", e.id)
            return ""

    # -- wires -------------------------------------------------------------------
    # sink -> [(edge, driver, invert, sink end)]
    wires: dict[str, list[tuple[Cell, _End, bool, _End]]] = {}
    const_uses: dict[str, list[str]] = {c.id: [] for c in const_cells}
    wire_ids: set[str] = set()
    joints = {c.id for c in cells if c.vertex and c.grtl is None and c.style.get("shape") == "waypoint"}
    joined = _join(cells, joints, ends, bad, blamed)
    for c in cells:
        if c.id in joined.used:  # a junction that is wired, or one of its wires
            wire_ids.add(c.id)
    for e, driver, invert, sink in joined.wires:
        wires.setdefault(sink.name, []).append((e, driver, invert, sink))
        if sink.kind == "label":
            const_uses[sink.cell].append(e.id)
    for cid, es in joined.driven.items():
        if cid in const_uses:
            const_uses[cid] += es
    for e in cells:
        if not e.edge or e.id in joined.used:
            continue
        s = ends.get(e.source or "") or _End("float" if not e.source else "deco", cell=e.source or "")
        t = ends.get(e.target or "") or _End("float" if not e.target else "deco", cell=e.target or "")
        if s.kind in ("float", "deco") and t.kind in ("float", "deco"):
            # A decoration. Say so: it may have been meant as a wire.
            shapes = [x.cell for x in (s, t) if x.kind == "deco"]
            named = [d for d in (_describe(by_id.get(i)) for i in shapes) if d]
            where = ("attached to shapes that are not parts from the shape library"
                     + (f" ({', '.join(named)})" if named else "") if shapes else "not attached to anything")
            hint = next(filter(None, (standard_hint(by_id.get(i)) for i in shapes)), "")
            warnings.append(f"a line is {where}: it is only a drawing, not in the SV{' - ' + hint if hint else ''}  "
                            f"[cell: {', '.join([e.id, *shapes])}]")
            continue
        wire_ids.add(e.id)
        if "other" in (s.kind, t.kind):
            blamed.update((s.cell, t.cell))
            continue
        problems = False
        for end in (s, t):
            if end.kind == "float":
                bad("floating wire: one end is not attached to a pin/port/constant", e.id)
                problems = True
            elif end.kind == "deco":
                bad(standard_hint(by_id.get(end.cell)) or "wire connects to a shape without grtl attributes",
                    e.id, end.cell)
                problems = True
            elif end.kind == "block":
                bad(f"wire is attached to the body of '{end.name}', not to a pin", e.id, end.cell)
                problems = True
            elif end.kind == "tray":
                bad("wire is attached to a part in the parts tray: copy the part out first "
                    "(Cmd/Ctrl + drag)", e.id, end.cell)
                problems = True
            elif end.kind == "stale":
                bad(f"{end.name}: the module has no such port any more: delete the wire, or move it "
                    "to another pin", e.id, end.cell)
                problems = True
            elif end.direction == "inout":
                bad(f"{end.name}: inout ports are not supported", e.id)
                problems = True
        if problems:
            blamed.update((s.cell, t.cell))
            continue
        if s.is_driver and t.is_sink:
            driver, sink, sink_at_target = s, t, True
        elif t.is_driver and s.is_sink:
            driver, sink, sink_at_target = t, s, False
        else:
            what = "two drivers (outputs)" if s.is_driver else "two inputs"
            bad(f"wire connects {what}: {s.name} - {t.name}", e.id)
            blamed.update((s.cell, t.cell))
            continue
        end_arrow = e.style.get("endArrow", "classic")
        start_arrow = e.style.get("startArrow", "none")
        sink_arrow, driver_arrow = (end_arrow, start_arrow) if sink_at_target else (start_arrow, end_arrow)
        if driver_arrow == INVERT_MARK:
            bad("inversion bubble must be on the input (sink) end of the wire", e.id)
            continue
        invert = sink_arrow == INVERT_MARK
        if invert and driver.kind == "const":
            bad("constants cannot be inverted: change the value instead", e.id)
            continue
        wires.setdefault(sink.name, []).append((e, driver, invert, sink))
        if sink.kind == "label":
            const_uses[sink.cell].append(e.id)
        if driver.kind in ("const", "label"):
            const_uses[driver.cell].append(e.id)

    sources: dict[str, str] = {}
    for sink, ws in wires.items():
        if len(ws) > 1:
            bad(f"{sink} is driven by {len(ws)} wires", *(w[0].id for w in ws))
            continue
        e, driver, invert, _sink = ws[0]
        select = select_of(e)
        if select and driver.kind == "const":
            bad("constants have no parts: change the value instead", e.id)
        elif select and driver.select:
            bad(f"{driver.name}{driver.select} and {select} on its wire: write it in one place", e.id, driver.cell)
        sources[sink] = ("~" if invert else "") + driver.name + (select or driver.select)
    at_sinks = {w[0].id for ws in wires.values() for w in ws}
    for e in cells:  # (wires with a problem have been reported)
        if e.id in joined.used and e.edge and e.id not in at_sinks and select_of(e):
            bad("write the part of a signal on the wire at the input, not before the junction", e.id)
    for c in const_cells:
        n = len(const_uses[c.id])
        if n != 1:
            what = (f"net label {c.attrs.get('name', '')}" if c.grtl == "label"
                    else f"constant {c.attrs.get('value', '')}")
            bad(f"{what} must connect to exactly one pin (has {n}); copy it for each pin",
                c.id, *const_uses[c.id])

    # -- decorations ---------------------------------------------------------------
    semantic_ids = set(ends) | wire_ids | {dc.id}
    semantic_ids |= {t.id for e in wire_ids for t in texts.get(e, [])}
    decorations: list[str] = []
    for c in cells:
        if c.id in semantic_ids or c.id in root_ids or c.id == first_layer:
            continue
        if c.parent in semantic_ids:
            bad("shapes inside circuit shapes are not supported (move it out)", c.id, c.parent or "")
            continue
        elem = c.elem
        if c.parent == LAYER_ID or (c.parent == first_layer and first_layer != "1"):
            elem = ET.fromstring(ET.tostring(elem))
            mx = elem if elem.tag == "mxCell" else elem.find("mxCell")
            if mx is not None:
                mx.set("parent", "1")
        decorations.append(raw(elem))

    # -- design ----------------------------------------------------------------------
    def pos(cid: str) -> tuple[float, float]:
        return abs_xy(by_id[cid])

    ports: dict[str, TopPort] = {}
    # New ports: inputs first, then outputs, each from the top (a port the YAML has
    # already keeps its place there).
    for name in sorted(port_cell, key=lambda n: (port_raw[n][0] == "output", pos(port_cell[n])[1],
                                                 pos(port_cell[n])[0])):
        direction, ptype = port_raw[name]
        ports[name] = TopPort.model_validate(
            {"dir": direction, "type": ptype, "from": sources.get(name) if direction == "output" else None}
        )
    nodes: dict[str, AnyNode] = {}
    for inst in sorted(node_cell, key=lambda n: (pos(node_cell[n])[0], pos(node_cell[n])[1])):
        kind, module, params, unused = node_raw[inst]
        if kind == "concat":
            nodes[inst] = ConcatNode(kind="concat", inputs=[
                sources.get(f"{inst}.in{i + 1}", "") for i in range(concat_size[inst])])
            continue
        m = mods.get(module)
        order = [p.name for p in m.ports] if m else []
        connect = {p: sources[sink_of(inst, p)] for p in order if sink_of(inst, p) in sources}
        data = {"kind": kind, "module": module, "params": params, "connect": connect, "unused": unused}
        if kind == "stub":
            declared = stubs.by_cell.get(node_cell[inst], {})
            data["connect"] = {p: sources[sink_of(inst, p)] for p in declared if sink_of(inst, p) in sources}
            nodes[inst] = StubNode.model_validate({**data, "ports": declared})
        else:
            nodes[inst] = LogicNode.model_validate(data) if kind == "logic" else BlockNode.model_validate(data)
    for sink in sources:
        inst, _, port = sink.rpartition(".")
        if inst and inst in node_raw and inst not in concat_size and mods.get(node_raw[inst][1]) is None:
            nodes[inst].connect[port] = sources[sink]

    design = Design(
        top=top,
        filelist=filelist,
        symbols=symbols,
        sv=sv_style,
        logic_modules=split_list(dc.attrs.get("logic_modules", "")),
        parameters=parameters,
        ports=ports,
        nodes=nodes,
    )

    # -- layout ----------------------------------------------------------------------
    def xy(cid: str) -> XY:
        x, y = pos(cid)
        return XY(x=num(x), y=num(y))

    layout = Layout(
        rules=rules,
        title=xy(dc.id),
        nodes={n: xy(node_cell[n]) for n in nodes},
        ports={n: xy(port_cell[n]) for n in ports},
        consts={},
        wires={},
        decorations=decorations,
        pages=[raw(p) for p in pages[1:]],
    )
    for sink, ws in wires.items():
        e, driver, _inv, sink_end = ws[0]
        if driver.kind == "const":
            layout.consts[sink] = xy(driver.cell)
        elif driver.kind == "label" or sink_end.kind == "label":
            label = driver if driver.kind == "label" else sink_end
            layout.labels[sink] = xy(label.cell)
            continue  # a label's wire is always straight
        if e.points and not {e.source, e.target} & joints:
            ox, oy = offset_of(e.parent)
            pts: list[tuple[float, float]] = [(num(x + ox), num(y + oy)) for x, y in e.points]
            if e.style.get(ROUTE_TAG) != route_tag(pts):  # bends changed by hand: keep them
                layout.wires[sink] = WireLayout(points=pts)

    # -- validation --------------------------------------------------------------------
    ref_cells: dict[str, list[str]] = {}
    for inst, cid in node_cell.items():
        ref_cells[f"node:{inst}"] = [cid]
    for key, cid in pin_cell.items():
        ref_cells[f"pin:{key}"] = [cid]
    for name, cid in port_cell.items():
        ref_cells[f"port:{name}"] = [cid]
    for sink, ws in wires.items():
        ref_cells[f"wire:{sink}"] = [w[0].id for w in ws]

    def cells_for(ref: str) -> list[str]:
        if ref in ref_cells:
            return ref_cells[ref]
        if ref.startswith("pin:"):  # pin without a shape: point at its block
            return ref_cells.get(f"node:{ref[4:].partition('.')[0]}", [])
        return []

    consequences: list[tuple[str, list[str]]] = []
    try:
        resolve(design, lib)
    except DesignError as de:
        for issue in de.issues:
            ids: list[str] = []
            for r in issue.refs:
                ids += [i for i in cells_for(r) if i not in ids]
            if blamed.intersection(ids) and ("is not connected" in issue.msg or "is not driven" in issue.msg):
                consequences.append((issue.msg, ids))
                continue
            bad(issue.msg, *ids)

    if not errors:  # never let a problem through because its cause was not reported
        for msg, ids in consequences:
            bad(msg, *ids)
    if errors:
        seen: set[str] = set()
        raise ImportFailed([m for m in errors if not (m in seen or seen.add(m))])
    return Imported(design, layout, ref_cells, dc.attrs.get(STAMP_ATTR) or None, warnings)


def _read_rules(dc: Cell, bad: Callable[..., None]) -> LayoutRules:
    """Layout rules from the title box's rule_* attributes (defaults if absent)."""
    data: dict[str, object] = {}
    for k in RULE_FIELDS:
        v = dc.attrs.get(f"rule_{k}")
        if v is None or (not v.strip() and k not in ("net_labels", "colors")):
            continue
        if k == "net_labels":
            data[k] = split_list(v)
        elif k == "colors":  # "clk=#e07000, rst_n=#7e3fbf"
            pairs = [item.partition("=") for item in re.split(r"[,\n]+", v) if item.strip()]
            for pat, eq, _color in pairs:
                if not eq:
                    bad(f"rule_colors: '{pat.strip()}' should be <signal>=<colour>", dc.id)
            data[k] = {pat.strip(): color.strip() for pat, eq, color in pairs if eq}
        else:
            data[k] = v.strip()
    try:
        return LayoutRules.model_validate(data)
    except ValidationError as e:
        for err in e.errors():
            field_name = str(err["loc"][0]) if err["loc"] else "?"
            bad(f"rule_{field_name}: {err['msg']}", dc.id)
        return LayoutRules()


def _read_sv(dc: Cell, bad: Callable[..., None]) -> SvStyle:
    """SV formatting from the title box's sv_* attributes (defaults if absent)."""
    data: dict[str, object] = {}
    for k in SV_FIELDS:
        v = dc.attrs.get(f"sv_{k}")
        if v is None:
            continue
        if k == "header":
            data[k] = [line for line in v.split("\n")] if v else []
        elif v.strip():
            data[k] = v.strip()
    try:
        return SvStyle.model_validate(data)
    except ValidationError as e:
        for err in e.errors():
            field_name = str(err["loc"][0]) if err["loc"] else "?"
            bad(f"sv_{field_name}: {err['msg']}", dc.id)
        return SvStyle()

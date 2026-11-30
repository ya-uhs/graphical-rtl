"""Validation of a design against the SV library, and resolution of its wiring.

Everything that is ambiguous is an error; nothing is guessed. Each issue carries
references ("node:u_x", "wire:u_x.a", "port:clk", "pin:u_x.y") so that the
draw.io importer can point at the offending shapes.
"""

from __future__ import annotations

import difflib
import fnmatch
import re
from collections.abc import Iterable
from dataclasses import dataclass, field, replace

from .schema import (
    CONCAT_OUT,
    EXPR_RE,
    PARAM_VALUE_RE,
    SV_KEYWORDS,
    ConcatNode,
    Const,
    Design,
    PinRef,
    PortRef,
    Source,
    is_ident,
    names_in,
    parse_source,
    parse_stub_port,
    sink_of,
)
from .stubs import Stub, stubs_of
from .svlib import Direction, IfaceRef, InstSpec, ModuleInfo, PortInfo, SvLibrary


@dataclass(frozen=True)
class Issue:
    msg: str
    refs: tuple[str, ...] = ()

    def __str__(self) -> str:
        return self.msg


class DesignError(Exception):
    def __init__(self, issues: list[Issue]):
        super().__init__("\n".join(str(i) for i in issues))
        self.issues = issues


@dataclass
class Resolved:
    """A validated design with all types known."""

    design: Design
    modules: dict[str, ModuleInfo]
    # Ports of each instance, with the instance's parameters applied.
    pins: dict[str, dict[str, PortInfo]]
    # Resolved type of each top-level port.
    port_types: dict[str, PortInfo]
    # sink id -> source
    sinks: dict[str, Source]
    # driver key ("u_x.y" or "port_name") -> sinks it drives, in design order
    fanout: dict[str, list[str]] = field(default_factory=dict[str, list[str]])
    # Interface output pins ("u_x.m_axis"): parameters of the interface instance
    # declared for them in the top (interface parameter -> SV value).
    iface_params: dict[str, dict[str, str]] = field(default_factory=dict[str, dict[str, str]])
    # The values of the top-level parameters that were tried (first: as they are).
    tries: list[dict[str, int]] = field(default_factory=list[dict[str, int]])
    # Wires that carry a part of a signal: sink -> type of that part.
    selects: dict[str, PortInfo] = field(default_factory=dict[str, PortInfo])

    def sink_type(self, sink: str) -> PortInfo:
        inst, _, port = sink.rpartition(".")
        return self.pins[inst][port] if inst else self.port_types[port]

    def is_concat(self, node: str) -> bool:
        return isinstance(self.design.nodes.get(node), ConcatNode)


def driver_key(src: Source) -> str | None:
    r = src.ref
    if isinstance(r, PinRef):
        return r.key
    if isinstance(r, PortRef):
        return r.port
    return None


def mismatch(src: PortInfo, dst: PortInfo, tries: list[dict[str, int]]) -> str:
    """How two signals differ ("" if they go together), for any of the values of the
    top-level parameters that were tried."""
    exact = bool(src.unpacked or dst.unpacked or src.is_enum or dst.is_enum)
    for i, values in enumerate(tries):
        (st, sw), (dt, dw) = src.view(i), dst.view(i)
        if not st or not dt:  # (these values make no sense here)
            continue
        if (st != dt) if exact else (sw != dw):
            what = f"{sw} vs {dw} bits" if sw != dw else f"{st} vs {dt}"
            return what if not i else f"{what} when {_values(values, src, dst)}"
    return ""


def _values(values: dict[str, int], *types: PortInfo) -> str:
    """The values of the parameters that these types depend on."""
    used = {n for t in types for n in names_in(t.type)} & set(values)
    return ", ".join(f"{k} = {v}" for k, v in values.items() if k in used or not used)


def width_expr(t: PortInfo) -> str:
    """How many bits, in terms of the top-level parameters."""
    if not t.at:
        return str(t.width)
    m = re.fullmatch(r"(?:logic|reg|bit)\s*\[(.+)-1:0\]", t.type)
    if m is None or EXPR_RE.fullmatch(m.group(1)) is None:
        return f"$bits({t.type})"
    e = m.group(1)
    return e if re.fullmatch(r"\w+|\([^()]*\)", e) else f"({e})"


_FLIP: dict[Direction, Direction] = {"input": "output", "output": "input", "inout": "inout"}


def _drivers(ref: IfaceRef, outside: bool) -> set[str]:
    """Members an endpoint drives. A top-level port is seen from outside: the
    module that instantiates the top drives what the port's modport receives."""
    return {m for m, d in ref.members if (_FLIP[d] if outside else d) == "output"}


def _norm_scalar(t: PortInfo) -> str:
    """'logic [0:0]' and 'logic' are the same thing for a port."""
    for base in ("logic", "bit", "reg"):
        if t.full_type in (f"{base} [0:0]", base):
            return base
    return t.full_type


def vector(width: int) -> str:
    return "logic" if width == 1 else f"logic [{width - 1}:0]"


def _joined(name: str, parts: list[PortInfo]) -> PortInfo:
    """The output of a concat."""
    total = sum(p.width for p in parts)
    n = max(len(p.at) for p in parts)
    if not n:
        return PortInfo(name, "output", vector(total), total)
    widths = [sum(p.view(i)[1] for p in parts) if all(p.view(i)[0] for p in parts) else 0 for i in range(n)]
    terms = [width_expr(p) for p in parts]
    fixed = sum(int(t) for t in terms if t.isdigit())
    text = "+".join([*(t for t in terms if not t.isdigit()), *([str(fixed)] if fixed else [])])
    return PortInfo(name, "output", f"logic [{text}-1:0]", total,
                    at=tuple((vector(w), w) if w else ("", 0) for w in widths))


def other_values(params: dict[str, int]) -> list[dict[str, int]]:
    """Other values for the top-level parameters, such that two of them are never equal by
    chance when they were (or differ by what they did)."""
    return [{k: v + 1 + 2 * i for i, (k, v) in enumerate(params.items())},
            {k: 2 * v + 8 * (i + 1) * (i + 1) for i, (k, v) in enumerate(params.items())}]


def _seen(p: PortInfo | None) -> tuple[str, int]:
    return (_norm_scalar(p), p.width) if p is not None and "<error>" not in p.type else ("", 0)


def _select_text(t: PortInfo, select: str) -> str:
    """The type of bits [A:B] in terms of the parameters."""
    m = re.search(r"\[([^\[\]:]+):([^\[\]:]+)\]$", select)
    if m is None:
        return t.type
    a, b = m.groups()
    return f"logic [{a}:0]" if b == "0" else f"logic [({a})-({b}):0]"


def _source_texts(design: Design) -> list[str]:
    return [*(p.from_ for p in design.ports.values() if p.from_),
            *(s for n in design.nodes.values() for s in n.connect.values())]


def param_sv(value: int | str) -> str:
    return str(value)


def logic_module(design: Design, module: str) -> bool:
    return any(fnmatch.fnmatchcase(module, pat) for pat in design.logic_modules)


def did_you_mean(name: str, options: Iterable[str], what: str = "", hide: Iterable[str] = ()) -> str:
    """" (did you mean x?)" for an unknown name, else a list of what there is."""
    names = sorted(options)
    close = difflib.get_close_matches(name, names, 2, 0.5)
    if close:
        return f" (did you mean {' or '.join(close)}?)"
    names = [n for n in names if n not in set(hide)]
    if not what or not names:
        return ""
    return f" ({what}: {', '.join(names[:12])}{', ...' if len(names) > 12 else ''})"


def _not_as_declared(s: Stub, m: ModuleInfo) -> list[str]:
    """How a module differs from the stub that stood for it."""
    real = {p.name: p for p in m.ports}
    out = [f"no port {n}" for n in s.ports if n not in real]
    out += [f"new port {n}" for n in real if n not in s.ports]
    for n, decl in s.ports.items():
        p = real.get(n)
        d, t = parse_stub_port(decl)
        if p is None:
            continue
        if d is not None and p.direction != d:
            out.append(f"{n} is an {p.direction}")
        elif not s.params and " ".join(t.split()) not in (p.full_type, _norm_scalar(p)):
            out.append(f"{n} is {p.full_type}")
    return out


def resolve(design: Design, lib: SvLibrary) -> Resolved:
    """Validate the design. Raises DesignError with every problem found."""
    issues: list[Issue] = []

    def err(msg: str, *refs: str) -> None:
        issues.append(Issue(msg, refs))

    mods = lib.modules
    issues += [Issue(f"library: {e}") for e in lib.library_errors()]

    # -- names -----------------------------------------------------------------
    if not is_ident(design.top):
        err(f"top: '{design.top}' is not a valid module name")
    if design.top in mods:
        err(f"top: '{design.top}' is also a module in the library")
    names: dict[str, str] = {}
    for kind, table in (("param", design.parameters), ("port", design.ports), ("node", design.nodes)):
        for n in table:
            if not is_ident(n) or n.startswith("__"):
                err(f"{kind} '{n}': not a valid identifier", f"{kind}:{n}")
            elif n in names:
                err(f"'{n}' is used both as {names[n]} and {kind}", f"{kind}:{n}")
            else:
                names[n] = kind

    # -- stubs -------------------------------------------------------------------
    stubs, differ = stubs_of(design)
    for iname, msg in differ:
        err(f"{iname}: {msg}", f"node:{iname}")
    for iname, node in design.instances.items():
        if node.kind != "stub":
            if node.module in lib.stubs:
                err(f"{iname}: '{node.module}' is only a stub: mark this one as a stub, too", f"node:{iname}")
            continue
        if not is_ident(node.module):
            err(f"{iname}: '{node.module}' is not a valid module name", f"node:{iname}")
        m = mods.get(node.module)
        if node.module in lib.written and m is not None:
            wrong = _not_as_declared(stubs[node.module], m)
            if wrong:
                err(f"{iname}: '{node.module}' is written by now (it is in the file list), and not as the "
                    f"stub says: {', '.join(wrong)}", f"node:{iname}")

    # -- parameters ------------------------------------------------------------
    specs: dict[str, InstSpec] = {}
    for iname, node in design.instances.items():
        m = mods.get(node.module)
        if m is None:
            why = lib.module_error(node.module)
            err(
                f"{iname}: module '{node.module}' "
                + (f"cannot be elaborated: {why}" if why else "is not in the file list"
                   + did_you_mean(node.module, mods, "modules", hide=lib.builtin)),
                f"node:{iname}",
            )
            continue
        params: dict[str, str] = {}
        for pname, pval in node.params.items():
            pi = m.param(pname)
            if pi is None:
                err(f"{iname}: module '{m.name}' has no parameter '{pname}'"
                    + did_you_mean(pname, [x.name for x in m.params]), f"node:{iname}")
                continue
            text = param_sv(pval)
            if not pi.is_type and not PARAM_VALUE_RE.fullmatch(text) and (
                    not EXPR_RE.fullmatch(text) or text.count("(") != text.count(")")):
                err(f"{iname}: parameter {pname}: '{text}' is not a literal, a top parameter or a calculation",
                    f"node:{iname}")
                continue
            other = [n for n in names_in(text) if n not in design.parameters] if not pi.is_type else []
            if other and not text.startswith('"'):
                err(f"{iname}: parameter {pname}: '{other[0]}' is not a top-level parameter"
                    + did_you_mean(other[0], design.parameters), f"node:{iname}")
                continue
            params[pname] = text
        specs[iname] = InstSpec(node.module, params)

    explicit = {f"port:{n}": p.type for n, p in design.ports.items() if p.type}
    elab = lib.elaborate(design.parameters, specs, explicit)
    for key, msg in elab.errors:
        err(f"{key.split(':', 1)[1] if key else 'elaboration'}: {msg}", *([key] if key else []))

    # Types that depend on top-level parameters: also look at them with other values.
    tops = set(design.parameters)
    texts = [v for s in specs.values() for v in s.params.values()] + list(explicit.values())
    texts += [t for t in _source_texts(design) if "[" in t]
    tries = [design.parameters]
    if tops and any(tops & set(names_in(t)) for t in texts):
        tries += other_values(design.parameters)
    elabs = [elab, *(lib.elaborate(v, specs, explicit) for v in tries[1:])]
    pins: dict[str, dict[str, PortInfo]] = {}
    for n, ps in elab.ports.items():
        pins[n] = {p.name: p for p in ps}
        for k, p in pins[n].items():
            at = tuple(_seen(next((x for x in e.ports.get(n, []) if x.name == k), None)) for e in elabs)
            if p.iface is None and len(set(at)) > 1:
                pins[n][k] = replace(p, type=elab.written.get(n, {}).get(k, p.type), at=at)
    # What was written in terms of the parameters has to be the same thing for all of them.
    written = {f"{n}.{k}": p for n, ps in pins.items() for k, p in ps.items() if p.at}
    if written:
        probes = [lib.measure(v, written) for v in tries]
        for key, p in written.items():
            n = key.partition(".")[0]
            if any(t and _seen(got.get(key))[0] != t for (t, _w), got in zip(p.at, probes)):
                err(f"{key}: its type depends on a top-level parameter in a way that cannot be written in the top "
                    f"('{p.type}'): pass a literal value instead", f"node:{n}")

    concats = {k: n for k, n in design.nodes.items() if isinstance(n, ConcatNode)}
    for iname, node in concats.items():  # how wide they are follows from what goes in
        if len(node.inputs) < 2:
            err(f"{iname}: a concat needs two inputs or more", f"node:{iname}")
        pins[iname] = {p: PortInfo(p, "input", "logic", 0) for p in node.pins}
        pins[iname][CONCAT_OUT] = PortInfo(CONCAT_OUT, "output", "logic", 0)
    pins = {n: pins[n] for n in design.nodes if n in pins}

    # -- sources ---------------------------------------------------------------
    sinks: dict[str, Source] = {}

    def check_source(sink: str, text: str, refs: tuple[str, ...]) -> None:
        try:
            src = parse_source(text, design.ports)
        except ValueError as e:
            err(f"{sink}: {e}", *refs)
            return
        r = src.ref
        if isinstance(r, PortRef):
            p = design.ports.get(r.port)
            if p is None:
                err(f"{sink}: no top-level port '{r.port}'" + did_you_mean(r.port, design.ports), *refs)
                return
            if p.dir != "input":
                err(f"{sink}: '{r.port}' is an output port and cannot drive", *refs)
                return
        elif isinstance(r, PinRef):
            n = design.nodes.get(r.inst)
            if n is None:
                err(f"{sink}: no instance '{r.inst}'" + did_you_mean(r.inst, design.nodes), *refs)
                return
            if r.inst in pins:
                pi = pins[r.inst].get(r.port)
                if pi is None:
                    err(f"{sink}: '{r.inst}' is a concat: its output is {r.inst}.{CONCAT_OUT}"
                        if isinstance(n, ConcatNode) else f"{sink}: '{n.module}' has no port '{r.port}'"
                        + did_you_mean(r.port, pins[r.inst]), *refs)
                    return
                if pi.direction != "output":
                    err(f"{sink}: '{r.key}' is an {pi.direction} and cannot drive", *refs)
                    return
        sinks[sink] = src

    for pname, port in design.ports.items():
        if port.dir == "output":
            if port.from_ is None:
                err(f"output port '{pname}' is not driven", f"port:{pname}")
            else:
                check_source(pname, port.from_, (f"wire:{pname}", f"port:{pname}"))
        elif port.from_ is not None:
            err(f"input port '{pname}' cannot have 'from'", f"port:{pname}")

    for iname, node in design.nodes.items():
        if iname not in pins:
            continue
        for pname, pi in pins[iname].items():
            if pi.direction == "inout":
                err(f"{iname}.{pname}: inout ports are not supported", f"pin:{iname}.{pname}")
            elif pi.direction == "input" and pname not in node.connect:
                err(f"{iname}.{pname}: input is not connected", f"pin:{iname}.{pname}")
        for pname, text in node.connect.items():
            sink = sink_of(iname, pname)
            pi = pins[iname].get(pname)
            if pi is None and not isinstance(node, ConcatNode):
                err(f"{sink}: '{node.module}' has no port '{pname}'"
                    + did_you_mean(pname, pins[iname]), f"wire:{sink}", f"node:{iname}")
                continue
            if pi is not None and pi.direction != "input":
                err(f"{sink}: '{pname}' is an {pi.direction}; only inputs are listed in connect",
                    f"wire:{sink}")
                continue
            check_source(sink, text, (f"wire:{sink}",))

    # -- fan-out and unused pins ---------------------------------------------
    fanout: dict[str, list[str]] = {}
    for sink, src in sinks.items():
        k = driver_key(src)
        if k is not None:
            fanout.setdefault(k, []).append(sink)

    for pname, port in design.ports.items():
        if port.dir == "input" and pname not in fanout:
            err(f"input port '{pname}' is not connected", f"port:{pname}")
    for iname, node in design.nodes.items():
        if iname not in pins:
            continue
        unused = [] if isinstance(node, ConcatNode) else node.unused
        for u in unused:
            assert not isinstance(node, ConcatNode)
            pi = pins[iname].get(u)
            if pi is None or pi.direction != "output":
                err(f"{iname}: unused '{u}' is not an output of '{node.module}'", f"node:{iname}")
            elif f"{iname}.{u}" in fanout:
                err(f"{iname}.{u} is listed as unused but drives "
                    f"{', '.join(fanout[f'{iname}.{u}'])}", f"pin:{iname}.{u}")
        for pname, pi in pins[iname].items():
            key = f"{iname}.{pname}"
            if pi.direction == "output" and key not in fanout and pname not in unused:
                err(f"{key}: output is not connected" + ("" if iname in concats
                    else " (list it in 'unused' if intended)"), f"pin:{key}")

    # -- types: input ports, parts of signals, concats, output ports -------------------
    port_types: dict[str, PortInfo] = {}
    selects: dict[str, PortInfo] = {}

    def infer(pname: str, seen: list[PortInfo]) -> None:
        port = design.ports[pname]
        if port.type:
            t = elab.types.get(f"port:{pname}")
            if t is not None:
                at = tuple(_seen(e.types.get(f"port:{pname}")) for e in elabs)
                # (in terms of the parameters, as it was given)
                own = bool(tops & set(names_in(port.type)))
                port_types[pname] = PortInfo(pname, port.dir, " ".join(port.type.split()) if own else t.type, t.width,
                                             "" if own else t.unpacked, t.is_enum, at=at if len(set(at)) > 1 else ())
            return
        # (interface ports always take their type from the pins they are wired to)
        if not seen:
            if pname in sinks or pname in fanout:
                err(f"port '{pname}': cannot infer its type (only wired to ports/constants/concats, or only "
                    "in part); give 'type'", f"port:{pname}")
            return
        kinds = {_norm_scalar(t) for t in seen}
        same = all(len({t.view(i) if t.at else (_norm_scalar(t), t.width) for t in seen} - {("", 0)}) < 2
                   for i in range(len(tries)))
        if not same:
            err(f"port '{pname}': connected pins have different types "
                f"({', '.join(sorted(kinds))}); give 'type'", f"port:{pname}")
            return
        t = min(seen, key=lambda t: len(t.type))  # the same in other words: the shortest
        tname = _norm_scalar(t) if not (t.unpacked or t.iface) else t.type
        port_types[pname] = PortInfo(pname, port.dir, tname, t.width, t.unpacked, t.is_enum,
                                     t.iface, at=t.at)

    for pname, port in design.ports.items():
        if port.dir == "input":
            to = [s.rpartition(".") for s in fanout.get(pname, []) if not sinks[s].select]
            infer(pname, [pins[i][p] for i, _, p in to if i in pins and i not in concats])

    def base_type(src: Source) -> PortInfo | None:
        """Type of the whole signal a wire comes from."""
        if isinstance(src.ref, PinRef):
            return pins.get(src.ref.inst, {}).get(src.ref.port)
        return port_types.get(src.ref.port) if isinstance(src.ref, PortRef) else None

    wanted: dict[str, tuple[PortInfo, str]] = {}
    for sink, src in sinks.items():
        t = base_type(src)
        if not src.select or t is None:
            continue
        if isinstance(src.ref, PinRef) and src.ref.inst in concats:
            err(f"{sink}: {src}: cannot take a part of a concat: take it from what goes in", f"wire:{sink}")
        elif t.iface is not None:
            err(f"{sink}: {src}: cannot take a part of the interface {t.type}", f"wire:{sink}")
        else:
            wanted[sink] = (t, src.select)
    if wanted:
        found = [lib.select_types(v, wanted) for v in tries]
        selects, wrong = found[0]
        for sink, t in selects.items():
            at = tuple(_seen(f.get(sink)) for f, _ in found)
            if len(set(at)) > 1:
                selects[sink] = replace(t, type=_select_text(t, sinks[sink].select), at=at)
        for sink, msg in wrong.items():
            err(f"{sink}: {sinks[sink]}: {msg}", f"wire:{sink}")

    def type_of(sink: str) -> PortInfo | None:
        """Type of what arrives at a sink (None: a constant, or not known)."""
        src = sinks.get(sink)
        if src is None:
            return None
        return selects.get(sink) if src.select else base_type(src)

    # Concats, those that feed others first.
    state: dict[str, bool] = {}  # False: being looked at

    def join(name: str) -> None:
        state[name] = False
        total = 0
        parts: list[PortInfo] = []
        for p in concats[name].pins:
            sink = sink_of(name, p)
            src = sinks.get(sink)
            if src is None:
                total = -1
                continue
            r = src.ref
            if isinstance(r, PinRef) and r.inst in concats:
                if r.inst not in state:
                    join(r.inst)
                elif not state[r.inst]:
                    err(f"{sink}: the concats feed each other in a loop", f"wire:{sink}", f"node:{name}")
                    total = -1
                    continue
            t = type_of(sink)
            width = t.width if t is not None else 0
            if isinstance(r, Const):
                if r.width is None:
                    err(f"{sink}: {r.text} has no width: a concat needs a sized constant (e.g. 4'h0)", f"wire:{sink}")
                width = r.width or 0
            elif t is not None and (t.iface is not None or t.unpacked):
                err(f"{sink}: cannot join {t.full_type} with other signals", f"wire:{sink}")
                width = 0
            if not width:
                total = -1
                continue
            pins[name][p] = (PortInfo(p, "input", t.type, width, at=t.at) if t is not None and t.at
                             else PortInfo(p, "input", vector(width), width))
            parts.append(pins[name][p])
            total = total + width if total >= 0 else total
        if total > 0:
            pins[name][CONCAT_OUT] = _joined(CONCAT_OUT, parts)
        else:  # something is wrong with its inputs: nothing to say about what it drives
            del pins[name][CONCAT_OUT]
        state[name] = True

    for name in concats:
        if name not in state:
            join(name)

    for pname, port in design.ports.items():
        if port.dir == "output":
            t = type_of(pname)
            if t is not None and isinstance(sinks[pname].ref, PortRef) and t.iface is not None:
                port_types[pname] = t  # (an error, below)
                continue
            if t is not None or port.type or (pname in sinks and isinstance(sinks[pname].ref, Const)):
                infer(pname, [t] if t is not None else [])  # (else the problem is at its source)

    # -- widths ----------------------------------------------------------------
    for sink, src in sinks.items():
        inst, _, pname = sink.rpartition(".")
        if inst in concats:
            if src.invert and (t := type_of(sink)) is not None and t.is_enum:
                err(f"{sink}: cannot invert {t.full_type}", f"wire:{sink}")
            continue
        if inst:
            dst = pins.get(inst, {}).get(pname)
        else:
            dst = port_types.get(pname)
        if dst is None:
            continue
        r = src.ref
        if isinstance(r, Const):
            if dst.iface is not None:
                err(f"{sink}: a constant cannot drive the interface {dst.type}", f"wire:{sink}")
                continue
            if r.width is not None and (dst.is_enum or dst.unpacked):
                err(f"{sink}: constant {r.text} cannot drive {dst.full_type}", f"wire:{sink}")
            elif r.width is not None:
                what = mismatch(PortInfo("", "output", "", r.width, at=(("const", r.width),) * len(tries)),
                                replace(dst, is_enum=False), tries)
                if what:
                    err(f"{sink}: width mismatch: constant {r.text} is {r.width} bits, "
                        + (f"{sink} is {dst.width} bits" if r.width != dst.width else
                           f"{sink} is not ({what}); '0 and '1 fit any width"), f"wire:{sink}")
            continue
        s = type_of(sink)
        if s is None:
            continue
        if s.iface is not None or dst.iface is not None:
            if src.invert:
                err(f"{sink}: an interface cannot be inverted", f"wire:{sink}")
            elif s.iface is None or dst.iface is None:
                sig, ifc = (s, dst) if s.iface is None else (dst, s)
                err(f"{sink}: cannot connect the interface {ifc.type} to the signal "
                    f"{sig.full_type} ({src} -> {sink})", f"wire:{sink}")
            elif s.iface.interface != dst.iface.interface:
                err(f"{sink}: interface mismatch: {src} is {s.type}, {sink} is {dst.type}",
                    f"wire:{sink}")
            elif isinstance(r, PortRef) and not inst:
                err(f"{sink}: the interface port '{r.port}' cannot be passed straight to "
                    f"the output port '{pname}'", f"wire:{sink}")
            continue
        if src.invert and (s.is_enum or s.unpacked):
            err(f"{sink}: cannot invert {s.full_type}", f"wire:{sink}")
        elif what := mismatch(s, dst, tries):
            err(f"{sink}: width mismatch: {src} -> {sink} ({what})", f"wire:{sink}")

    # -- interfaces: modports and parameters ------------------------------------
    iface_params: dict[str, dict[str, str]] = {}
    ifdefs = lib.interfaces
    for iname, ips in pins.items():
        for pname, pi in ips.items():
            if pi.iface is None or pi.direction != "output":
                continue
            info = ifdefs.get(pi.iface.interface)
            if info is None:
                continue
            own = elab.params.get(iname, {})
            given = specs[iname].params if iname in specs else {}
            values: dict[str, str] = {}
            for p in info.params:
                if p.is_type:
                    continue
                values[p.name] = own.get(p.name, p.default)
                if len({e.params.get(iname, {}).get(p.name) for e in elabs}) > 1:
                    if p.name in given:
                        values[p.name] = given[p.name]
                    else:
                        err(f"{iname}.{pname}: {pi.iface.interface} has the parameter {p.name}, which {iname} "
                            f"calculates from a top-level parameter: set {p.name} there", f"node:{iname}")
            iface_params[f"{iname}.{pname}"] = values
    for key, sinks_of in fanout.items():
        if "." in key:
            inst, _, pname = key.partition(".")
            drv = pins.get(inst, {}).get(pname)
            outside = False
        else:
            drv = port_types.get(key)
            outside = True
        if drv is None or drv.iface is None:
            continue
        ends: list[tuple[str, IfaceRef, bool]] = [(key, drv.iface, outside)]
        for sk in sinks_of:
            st = sinks.get(sk)
            t = (pins.get(sk.rpartition(".")[0], {}).get(sk.rpartition(".")[2])
                 if "." in sk else port_types.get(sk))
            if st is None or t is None or t.iface is None or t.iface.interface != drv.iface.interface:
                break
            ends.append((sk, t.iface, "." not in sk))
        else:
            count: dict[str, list[str]] = {m: [] for m, _ in drv.iface.members}
            for name, ref, out in ends:
                for m in _drivers(ref, out):
                    count.setdefault(m, []).append(name + (" (outside)" if out else ""))
            wires = [f"wire:{sk}" for sk in sinks_of]
            for m, who in count.items():
                if len(who) > 1:
                    err(f"{key}: {drv.iface.interface}.{m} is driven by {', '.join(who)} "
                        "(check the modports)", *wires)
                elif not who:
                    err(f"{key}: nothing drives {drv.iface.interface}.{m} "
                        "(check the modports)", *wires)
        # interface parameters must agree with same-named parameters of the sinks
        params = iface_params.get(key)
        if params:
            for sk in sinks_of:
                if "." not in sk:
                    continue
                sinst = sk.rpartition(".")[0]
                dinst = key.partition(".")[0]
                for pn, v in params.items():
                    for e, tried in zip(elabs, tries):
                        theirs = e.params.get(sinst, {}).get(pn)
                        ours = e.params.get(dinst, {}).get(pn, v)
                        if theirs is not None and theirs != ours:
                            err(f"{sk}: {drv.iface.interface} has {pn}={ours} (from {key}) but "
                                f"{sinst} has {pn}={theirs}" + ("" if tried is tries[0] else " when "
                                + ", ".join(f"{a} = {b}" for a, b in tried.items())), f"wire:{sk}")
                            break

    # Generated net names (sv.net_name) must not clash with each other or other names.
    nets: dict[str, str] = {}
    for iname in pins:
        for pname, pi in pins[iname].items():
            if pi.direction != "output" or iname in concats:
                continue
            net = design.sv.net(iname, pname)
            if net in names:
                err(f"'{net}' clashes with the net name generated for {iname}.{pname} "
                    f"(sv.net_name: {design.sv.net_name})", f"{names[net]}:{net}")
            elif net in SV_KEYWORDS:
                err(f"the net name for {iname}.{pname} is the keyword '{net}'", f"pin:{iname}.{pname}")
            elif net in nets:
                err(f"{iname}.{pname} and {nets[net]} both get the net name '{net}' "
                    f"(sv.net_name: {design.sv.net_name})", f"pin:{iname}.{pname}")
            else:
                nets[net] = f"{iname}.{pname}"

    if issues:
        raise DesignError(issues)
    return Resolved(design, mods, pins, port_types, sinks, fanout, iface_params, tries, selects)


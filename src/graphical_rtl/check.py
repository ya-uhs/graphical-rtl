"""Validation of a design against the SV library, and resolution of its wiring.

Everything that is ambiguous is an error; nothing is guessed. Each issue carries
references ("node:u_x", "wire:u_x.a", "port:clk", "pin:u_x.y") so that the
draw.io importer can point at the offending shapes.
"""

from __future__ import annotations

import fnmatch
from dataclasses import dataclass, field

from .schema import (
    PARAM_VALUE_RE,
    Const,
    Design,
    PinRef,
    PortRef,
    Source,
    is_ident,
    parse_source,
    sink_of,
)
from .svlib import InstSpec, ModuleInfo, PortInfo, SvLibrary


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

    def sink_type(self, sink: str) -> PortInfo:
        inst, _, port = sink.rpartition(".")
        return self.pins[inst][port] if inst else self.port_types[port]

    def source_type(self, src: Source) -> PortInfo | None:
        r = src.ref
        if isinstance(r, PinRef):
            return self.pins[r.inst][r.port]
        if isinstance(r, PortRef):
            return self.port_types[r.port]
        return None


def driver_key(src: Source) -> str | None:
    r = src.ref
    if isinstance(r, PinRef):
        return r.key
    if isinstance(r, PortRef):
        return r.port
    return None


def compatible(src: PortInfo, dst: PortInfo) -> bool:
    if src.unpacked or dst.unpacked or src.is_enum or dst.is_enum:
        return src.full_type == dst.full_type
    return src.width == dst.width


def _norm_scalar(t: PortInfo) -> str:
    """'logic [0:0]' and 'logic' are the same thing for a port."""
    for base in ("logic", "bit", "reg"):
        if t.full_type in (f"{base} [0:0]", base):
            return base
    return t.full_type


def param_sv(value: int | str) -> str:
    return str(value)


def logic_module(design: Design, module: str) -> bool:
    return any(fnmatch.fnmatchcase(module, pat) for pat in design.logic_modules)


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

    # -- parameters ------------------------------------------------------------
    specs: dict[str, InstSpec] = {}
    for iname, node in design.nodes.items():
        m = mods.get(node.module)
        if m is None:
            why = lib.module_error(node.module)
            err(
                f"{iname}: module '{node.module}' "
                + (f"cannot be elaborated: {why}" if why else "is not in the file list"),
                f"node:{iname}",
            )
            continue
        params: dict[str, str] = {}
        for pname, pval in node.params.items():
            pi = m.param(pname)
            if pi is None:
                err(f"{iname}: module '{m.name}' has no parameter '{pname}'", f"node:{iname}")
                continue
            text = param_sv(pval)
            if not pi.is_type and not PARAM_VALUE_RE.fullmatch(text):
                err(f"{iname}: parameter {pname}: '{text}' is not a literal or a top parameter",
                    f"node:{iname}")
                continue
            if (
                not pi.is_type
                and isinstance(pval, str)
                and is_ident(pval)
                and pval not in design.parameters
            ):
                err(f"{iname}: parameter {pname}: '{pval}' is not a top-level parameter",
                    f"node:{iname}")
                continue
            params[pname] = text
        specs[iname] = InstSpec(node.module, params)

    explicit = {f"port:{n}": p.type for n, p in design.ports.items() if p.type}
    elab = lib.elaborate(design.parameters, specs, explicit)
    for key, msg in elab.errors:
        err(f"{key.split(':', 1)[1] if key else 'elaboration'}: {msg}", *([key] if key else []))

    # Port widths must not depend on top-level parameters (no parameter nodes yet):
    # elaborate again with every top parameter changed and compare.
    uses_top = {
        n for n, s in specs.items()
        if any(v in design.parameters for v in s.params.values())
    }
    if uses_top and not elab.errors:
        alt = lib.elaborate({k: v + 1 for k, v in design.parameters.items()},
                            {n: specs[n] for n in uses_top})
        for n in uses_top:
            if n in alt.ports and alt.ports[n] != elab.ports.get(n):
                err(f"{n}: a port type depends on a top-level parameter "
                    "(not supported yet: pass a literal value instead)", f"node:{n}")

    pins: dict[str, dict[str, PortInfo]] = {
        n: {p.name: p for p in ps} for n, ps in elab.ports.items()
    }

    # -- sources ---------------------------------------------------------------
    sinks: dict[str, Source] = {}

    def check_source(sink: str, text: str, refs: tuple[str, ...]) -> None:
        try:
            src = parse_source(text)
        except ValueError as e:
            err(f"{sink}: {e}", *refs)
            return
        r = src.ref
        if isinstance(r, PortRef):
            p = design.ports.get(r.port)
            if p is None:
                err(f"{sink}: no top-level port '{r.port}'", *refs)
                return
            if p.dir != "input":
                err(f"{sink}: '{r.port}' is an output port and cannot drive", *refs)
                return
        elif isinstance(r, PinRef):
            n = design.nodes.get(r.inst)
            if n is None:
                err(f"{sink}: no instance '{r.inst}'", *refs)
                return
            if r.inst in pins:
                pi = pins[r.inst].get(r.port)
                if pi is None:
                    err(f"{sink}: '{n.module}' has no port '{r.port}'", *refs)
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
            if pi is None:
                err(f"{sink}: '{node.module}' has no port '{pname}'", f"wire:{sink}", f"node:{iname}")
                continue
            if pi.direction != "input":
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
        for u in node.unused:
            pi = pins[iname].get(u)
            if pi is None or pi.direction != "output":
                err(f"{iname}: unused '{u}' is not an output of '{node.module}'", f"node:{iname}")
            elif f"{iname}.{u}" in fanout:
                err(f"{iname}.{u} is listed as unused but drives "
                    f"{', '.join(fanout[f'{iname}.{u}'])}", f"pin:{iname}.{u}")
        for pname, pi in pins[iname].items():
            key = f"{iname}.{pname}"
            if pi.direction == "output" and key not in fanout and pname not in node.unused:
                err(f"{key}: output is not connected (list it in 'unused' if intended)",
                    f"pin:{key}")

    # -- top-level port types --------------------------------------------------
    port_types: dict[str, PortInfo] = {}
    for pname, port in design.ports.items():
        if port.type:
            t = elab.types.get(f"port:{pname}")
            if t is not None:
                port_types[pname] = PortInfo(pname, port.dir, t.type, t.width, t.unpacked, t.is_enum)
            continue
        # Infer from the pins the port is wired to.
        if port.dir == "input":
            seen = [pins[s.rpartition(".")[0]][s.rpartition(".")[2]]
                    for s in fanout.get(pname, []) if "." in s and s.rpartition(".")[0] in pins]
        else:
            src = sinks.get(pname)
            seen = []
            if src is not None and isinstance(src.ref, PinRef) and src.ref.inst in pins:
                seen = [pins[src.ref.inst][src.ref.port]]
        if not seen:
            if pname in sinks or pname in fanout:
                err(f"port '{pname}': cannot infer its type (only wired to ports/constants); "
                    "give 'type'", f"port:{pname}")
            continue
        kinds = {_norm_scalar(t) for t in seen}
        if len(kinds) != 1:
            err(f"port '{pname}': connected pins have different types "
                f"({', '.join(sorted(kinds))}); give 'type'", f"port:{pname}")
            continue
        t = seen[0]
        tname = _norm_scalar(t) if not t.unpacked else t.type
        port_types[pname] = PortInfo(pname, port.dir, tname, t.width, t.unpacked, t.is_enum)

    # -- widths ----------------------------------------------------------------
    for sink, src in sinks.items():
        inst, _, pname = sink.rpartition(".")
        if inst:
            dst = pins.get(inst, {}).get(pname)
        else:
            dst = port_types.get(pname)
        if dst is None:
            continue
        r = src.ref
        if isinstance(r, Const):
            if r.width is not None and (dst.is_enum or dst.unpacked):
                err(f"{sink}: constant {r.text} cannot drive {dst.full_type}", f"wire:{sink}")
            elif r.width is not None and r.width != dst.width:
                err(f"{sink}: width mismatch: constant {r.text} is {r.width} bits, "
                    f"{sink} is {dst.width} bits", f"wire:{sink}")
            continue
        if isinstance(r, PinRef):
            s = pins.get(r.inst, {}).get(r.port)
        else:
            s = port_types.get(r.port)
        if s is None:
            continue
        if src.invert and (s.is_enum or s.unpacked):
            err(f"{sink}: cannot invert {s.full_type}", f"wire:{sink}")
        elif not compatible(s, dst):
            what = (f"{s.width} vs {dst.width} bits" if s.width != dst.width
                    else f"{s.full_type} vs {dst.full_type}")
            err(f"{sink}: width mismatch: {src} -> {sink} ({what})", f"wire:{sink}")

    # Net names "<inst>__<port>" must not clash with other names.
    for iname in pins:
        for pname in pins[iname]:
            net = f"{iname}__{pname}"
            if net in names:
                err(f"'{net}' clashes with a generated net name", f"{names[net]}:{net}")

    if issues:
        raise DesignError(issues)
    return Resolved(design, mods, pins, port_types, sinks, fanout)


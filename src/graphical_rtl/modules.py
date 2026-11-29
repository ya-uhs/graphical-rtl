"""`grtl modules`: what there is to build with, as text - for writing the YAML without
reading the SV (by hand, or by an AI)."""

from __future__ import annotations

from collections.abc import Collection

from .svlib import ModuleInfo, PortInfo, SvLibrary

BUILTIN_HEADER = "built-in parts (usable in every design; W is their width):"


def _type_text(p: PortInfo) -> str:
    if p.iface is not None:
        return f"{p.type}  (interface)"
    text = p.declared or p.full_type
    bits = f"{p.width} bit{'s' if p.width != 1 else ''}"
    return f"{text}  ({bits})" if p.declared or text != "logic" else text


def describe(m: ModuleInfo, note: str = "") -> list[str]:
    """One module: its parameters with their defaults, and its ports in their order."""
    ps = ", ".join(f"{'type ' if p.is_type else ''}{p.name} = {p.default}" for p in m.params)
    out = [m.name + (f" #({ps})" if ps else "") + (f"  -- {note}" if note else "")]
    if not note.startswith("stub"):  # (its comment is the tool's own)
        out += [f"  // {line}" for line in m.doc]
    w = max((len(p.name) for p in m.ports), default=0)
    out += [f"  {p.direction:<6} {p.name:<{w}}  {_type_text(p)}" for p in m.ports]
    return out


def _unusable(m: ModuleInfo) -> str:
    """Why a block of this module cannot be used, or ""."""
    for p in m.ports:
        if "<error>" in p.type:
            return f"the type of port '{p.name}' is not known"
        if p.direction == "inout":
            return f"port '{p.name}' is an inout (not supported)"
    return ""


def _short(m: ModuleInfo) -> str:
    """A built-in part on one line."""
    doc = m.doc[0].partition(" - ")[2] if m.doc else ""
    return f"  {m.name:<15} {', '.join(p.name for p in m.inputs)} -> {', '.join(p.name for p in m.outputs)}" + (
        f"  // {doc}" if doc else "")


def list_modules(lib: SvLibrary, only: Collection[str] = ()) -> list[str]:
    """The modules of a design's file list, its stubs, and the built-in parts; or some of them."""
    mods = lib.modules
    if only:
        blocks = [describe(mods[n], _note(lib, n)) for n in only]
        return [line for b in blocks for line in [*b, ""]][:-1]
    out: list[str] = []
    for n in sorted(mods):
        if n not in lib.builtin:
            out += [*describe(mods[n], _note(lib, n)), ""]
    for n, why in sorted(lib.module_errors.items()):
        out += [f"{n}  -- cannot be used: {why}", ""]
    out.append(BUILTIN_HEADER)
    ours = [n for n in sorted(mods) if n in lib.builtin]
    return out + [_short(mods[n]) for n in ours]


def _note(lib: SvLibrary, name: str) -> str:
    if why := _unusable(lib.modules[name]):
        return f"cannot be used: {why}"
    if name in lib.stubs:
        return "stub: not written yet"
    return "built in" if name in lib.builtin else ""

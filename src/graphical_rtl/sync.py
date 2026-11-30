"""Keeping <top>.yaml / <top>.layout.yaml and <top>.drawio in step, and generating SV.

The hashes of the three files after the last sync are kept in
`.<top>.sync.json`. Whichever side changed since then is converted to the other.
If both changed, the draw.io side is imported in memory and compared with the
YAML; if they differ, nothing is written and an error explains what to do.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import time
import xml.etree.ElementTree as ET
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from .check import DesignError, Resolved, did_you_mean, logic_module, resolve
from .concat import mark_bits
from .diff import Change, annotate, diff_designs
from .drawio import read_names, read_stamp
from .export import auto_layout, export_drawio, label_sinks
from .generate import generate_sv
from .importer import ImportFailed, Imported, import_drawio
from .library import build_library, same_library
from .modules import list_modules
from .refresh import refresh, sources_of, tray_place_of
from .schema import Design, Layout, design_to_data, layout_to_data
from .svlib import Filelist, SvError, SvLibrary
from .stubs import stub_sv, stubs_of
from .symbols import load_symbols, mark_untouched, read_drawings, write_symbols
from .yamlio import YamlError, load, load_design, load_design_text, load_layout, rename_keys, write

Log = Callable[[str], None]

YAML_HEADER = """\
# Connections (source of truth). Edit this file or the .drawio diagram, then
# `grtl generate`. See docs/usage.md for the format.
"""
LAYOUT_HEADER = """\
# Layout of the .drawio diagram (positions, wire bends, decorations).
# Written by graphical-rtl; usually edited through draw.io.
# rules: how export draws the diagram. Edit freely, then `grtl generate`
# (`grtl export --relayout` to place everything again). See docs/usage.md.
"""


class SyncError(Exception):
    pass


@dataclass(frozen=True)
class Paths:
    yaml: Path
    layout: Path
    drawio: Path
    state: Path

    @property
    def base(self) -> Path:
        return self.yaml.parent

    @classmethod
    def for_design(cls, path: Path) -> Paths:
        """Accepts <top>.yaml or <top>.drawio."""
        stem = path.name
        for suffix in (".layout.yaml", ".yaml", ".drawio"):
            if stem.endswith(suffix):
                stem = stem[: -len(suffix)]
                break
        d = path.parent
        return cls(d / f"{stem}.yaml", d / f"{stem}.layout.yaml", d / f"{stem}.drawio",
                   d / f".{stem}.sync.json")

    @property
    def stem(self) -> str:
        return self.yaml.name[: -len(".yaml")]


def _sha(path: Path) -> str | None:
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else None


def _hashes(p: Paths) -> dict[str, str | None]:
    return {"yaml": _sha(p.yaml), "layout": _sha(p.layout), "drawio": _sha(p.drawio)}


def _save_state(p: Paths) -> None:
    state: dict[str, object] = dict(_hashes(p))
    text = p.drawio.read_text() if p.drawio.exists() else None
    state["stamp"] = read_stamp(text) if text is not None else None
    state["names"] = read_names(text) if text is not None else {}
    state["symbols"] = _symbols_used(p)
    try:  # what both sides had: tells later which side changed what
        state["design"] = design_to_data(load_design(p.yaml))
    except YamlError:
        pass
    p.state.write_text(json.dumps(state, indent=2) + "\n")


def _load_state(p: Paths) -> dict[str, str | None]:
    try:
        data: object = json.loads(p.state.read_text())
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    items = cast(dict[str, object], data).items()
    return {k: v for k, v in items if isinstance(v, str)}


def _load_base(p: Paths) -> Design | None:
    """The connections as of the last sync, if recorded."""
    try:
        data: object = json.loads(p.state.read_text())
        if isinstance(data, dict):
            return Design.model_validate(cast(dict[str, object], data).get("design"))
    except (OSError, ValueError):
        pass
    return None


def _renames(p: Paths, imp: Imported) -> dict[str, dict[str, str]]:
    """Ports and blocks that are the same shape as at the last sync under a new name."""
    try:
        data: object = json.loads(p.state.read_text())
    except (OSError, ValueError):
        return {}
    names = cast(dict[str, object], data).get("names") if isinstance(data, dict) else None
    if not isinstance(names, dict):
        return {}
    last = cast(dict[str, object], names)
    out: dict[str, dict[str, str]] = {"ports": {}, "nodes": {}}
    for ref, cells in imp.cells.items():
        kind, _, name = ref.partition(":")
        old_kind, _, old = str(last.get(cells[0], "")).partition(":") if cells else ("", "", "")
        if kind in ("port", "node") and kind == old_kind and old != name:
            out[f"{kind}s"][old] = name
    return out


def library_for(p: Paths, design: Design) -> SvLibrary:
    stubs, _ = stubs_of(design)
    return SvLibrary.load(p.base, design.filelist, load_symbols(p.base, design.symbols),
                          {m: stub_sv(s) for m, s in stubs.items()})


def resolve_yaml(p: Paths) -> tuple[Resolved, SvLibrary]:
    design = load_design(p.yaml)
    if design.top != p.stem:
        raise SyncError(f"{p.yaml}: file name must be {design.top}.yaml (top is '{design.top}')")
    lib = library_for(p, design)
    return resolve(design, lib), lib


# ---------------------------------------------------------------------------
# One-way conversions
# ---------------------------------------------------------------------------


def do_export(p: Paths, log: Log, relayout: bool = False, redraw: bool = False) -> None:
    """YAML -> draw.io. Wires that still fit stay as they are drawn, unless redraw.
    relayout: also forget positions and bends (keep rules, decorations)."""
    res, lib = resolve_yaml(p)
    layout = load_layout(p.layout)
    if relayout:
        layout = Layout(rules=layout.rules, decorations=layout.decorations, pages=layout.pages)
    old = p.drawio.read_text() if p.drawio.exists() else None
    start = time.monotonic()
    text, lay = export_drawio(res, layout, old if old and not redraw and not relayout else "")
    _slow(res, lay, time.monotonic() - start, log)
    text, _notes = refresh(text, lib, place=tray_place_of(old) if old else None)  # with the parts tray
    if text != old:
        p.drawio.write_text(text)
    write(p.layout, layout_to_data(lay), LAYOUT_HEADER)
    log(f"export: {p.yaml.name} -> {p.drawio.name}")


SLOW = 5.0  # seconds
MANY = 8  # blocks


def _slow(res: Resolved, lay: Layout, seconds: float, log: Log) -> None:
    """Drawing took long: say what would help. Ports that go to many blocks are what
    takes time (and they read better as labels)."""
    if seconds < SLOW:
        return
    labelled = label_sinks(res, lay)
    wide = [k for k, sinks in res.fanout.items() if "." not in k and len(sinks) >= MANY and sinks[0] not in labelled]
    log(f"note: drawing the wires took {seconds:.0f} s (only the first time, or with --tidy)"
        + (f"; faster with labels instead of wires: net_labels: [{', '.join(wide)}] in the rules of the layout file"
           if wide else ""))


def _ordered_like(new: dict[str, object], old: object) -> dict[str, object]:
    """Keep the key order of the existing YAML (recursively for mappings)."""
    if not isinstance(old, Mapping):
        return new
    old_map = cast(Mapping[object, object], old)
    old_keys = [str(k) for k in old_map]
    out: dict[str, object] = {k: new[k] for k in old_keys if k in new}
    out.update({k: v for k, v in new.items() if k not in out})
    for k, v in out.items():
        if isinstance(v, dict) and k in old_keys:
            out[k] = _ordered_like(cast(dict[str, object], v), old_map[k])
    return out


def read_drawio(p: Paths) -> Imported:
    if not p.drawio.exists():
        raise SyncError(f"no such diagram: {p.drawio}")
    try:
        return import_drawio(p.drawio.read_text(), p.base)
    except ImportFailed as e:
        raise SyncError(f"{p.drawio}: cannot import:\n" + "\n".join(f"  {m}" for m in e.messages)) from e


def do_import(p: Paths, log: Log, imp: Imported | None = None) -> None:
    imp = imp or read_drawio(p)
    if imp.design.top != p.stem:
        raise SyncError(f"{p.drawio}: top is '{imp.design.top}' but the file is {p.drawio.name}")
    data = design_to_data(imp.design)
    renames = _renames(p, imp)
    if p.yaml.exists():
        old = load(p.yaml)
        rename_keys(old, renames)
        data = _ordered_like(data, old)
    write(p.yaml, data, YAML_HEADER, renames)
    write(p.layout, layout_to_data(imp.layout), LAYOUT_HEADER, renames)
    log(f"import: {p.drawio.name} -> {p.yaml.name}, {p.layout.name}")
    for w in imp.warnings:
        log(f"warning: {w}")


def same_as_yaml(p: Paths, imp: Imported) -> list[str]:
    """Differences between an imported diagram and the YAML files (empty: same)."""
    res, _lib = resolve_yaml(p)
    diffs: list[str] = []
    a, b = design_to_data(imp.design), design_to_data(res.design)
    for k in sorted(set(a) | set(b)):
        if a.get(k) != b.get(k):
            diffs.append(f"connections: '{k}' differs")
    lay, _geo = auto_layout(res, load_layout(p.layout))
    la, lb = layout_to_data(imp.layout), layout_to_data(lay)
    for k in sorted(set(la) | set(lb)):
        if la.get(k) != lb.get(k):
            diffs.append(f"layout: '{k}' differs")
    return diffs


def _what_differs(p: Paths, imp: Imported, diffs: list[str]) -> str:
    """Both sides changed: which changed what, as far as that can be told."""
    current, base = load_design(p.yaml), _load_base(p)
    sides = ([(f"changed in {p.yaml.name}:", diff_designs(base, current)),
              (f"changed in {p.drawio.name}:", diff_designs(base, imp.design))] if base is not None
             else [(f"{p.drawio.name}, compared with {p.yaml.name}:", diff_designs(current, imp.design))])
    lines: list[str] = []
    for title, changes in sides:
        lines += [f"  {title}", *([f"    {c}" for c in changes] or ["    (no connections)"])]
    known = {f"connections: '{k}' differs" for k in ("nodes", "ports", "parameters")}
    return "\n".join(lines + [f"  {d}" for d in diffs if d not in known])


def _refresh_symbols(p: Paths, filelist: str, symbols: str, log: Log) -> None:
    """The pins of the project's symbols follow the modules, too."""
    path = p.base / symbols
    if not symbols or not path.is_file():
        return
    old = path.read_text()
    _drawn, untouched = read_drawings(old)
    text, notes = refresh(old, SvLibrary.load(p.base, filelist), keep_size=True)
    if notes:
        path.write_text(mark_untouched(text, untouched) if untouched else text)
        for n in notes:
            log(f"update: {path.name}: {n}")


def _symbols_used(p: Paths) -> str:
    """Fingerprint of the symbols that the design's diagram is drawn with."""
    try:
        design = load_design(p.yaml)
        symbols = load_symbols(p.base, design.symbols)
    except (YamlError, SvError):
        return ""
    used = sorted({n.module for n in design.instances.values()} & set(symbols))
    return hashlib.sha1(repr([(m, symbols[m]) for m in used]).encode()).hexdigest()[:12] if used else ""


def refresh_diagram(p: Paths, log: Log, annotate: bool = False) -> None:
    """Follow the lower modules: give the blocks of the diagram the pins they have now."""
    if not p.drawio.exists():
        return
    old = p.drawio.read_text()
    try:
        sources = sources_of(old)
        if sources is None:
            return
        _refresh_symbols(p, *sources, log)
        text, notes = refresh(old, SvLibrary.load(p.base, sources[0], load_symbols(p.base, sources[1])), annotate)
    except (ET.ParseError, ValueError, SvError):
        return  # reported when the diagram or the modules are used
    if not notes:
        return
    in_step = _load_state(p).get("drawio") == _sha(p.drawio)
    p.drawio.write_text(text)
    for n in notes:
        log(f"update: {p.drawio.name}: {n}")
    if in_step:  # nobody edited the diagram: it still has nothing new for the YAML
        state = cast(dict[str, object], json.loads(p.state.read_text()))
        state["drawio"] = _sha(p.drawio)
        p.state.write_text(json.dumps(state, indent=2) + "\n")


def check_not_stale(p: Paths, state: dict[str, str | None], imp: Imported) -> None:
    """Refuse a diagram saved from a copy older than the last export.

    Typical case: the YAML was changed (by hand or by AI), `grtl generate`
    rewrote the .drawio, but draw.io still had the old diagram open and saved it
    over the new one. Importing it would silently undo the YAML change.
    """
    last = state.get("stamp")
    if not last or not imp.stamp or imp.stamp == last:
        return
    lost: list[str] = []
    try:
        current = load_design(p.yaml)
        lost = [str(c) for c in diff_designs(imp.design, current)]
    except ERRORS:
        pass
    raise SyncError(
        f"{p.drawio.name} was saved from an older copy of the diagram: it was made before the "
        f"last change to {p.yaml.name} (probably still open in draw.io from before)."
        + ("\nImporting it would undo these changes:\n" + "\n".join(f"  {x}" for x in lost)
           if lost else "")
        + f"\nReopen {p.drawio.name} in draw.io and redo the edit there, or run "
        f"`grtl import {p.drawio}` to keep this diagram anyway."
    )


# ---------------------------------------------------------------------------
# make generate
# ---------------------------------------------------------------------------


def sync(p: Paths, log: Log) -> str:
    """Bring both sides in step. Returns what was done."""
    refresh_diagram(p, log, annotate=True)
    state = _load_state(p)
    cur = _hashes(p)
    if cur["yaml"] is None and cur["drawio"] is None:
        raise SyncError(f"neither {p.yaml} nor {p.drawio} exists")
    if cur["drawio"] is None:
        do_export(p, log)
        action = "export"
    elif cur["yaml"] is None:
        do_import(p, log)
        action = "import"
    else:
        yaml_changed = (cur["yaml"], cur["layout"]) != (state.get("yaml"), state.get("layout"))
        drawio_changed = cur["drawio"] != state.get("drawio")
        if yaml_changed and drawio_changed:
            imp = read_drawio(p)
            diffs = same_as_yaml(p, imp)
            if diffs:
                why = ("there is no record of the last sync" if not state
                       else "both changed since the last sync")
                raise SyncError(
                    f"{p.yaml.name} and {p.drawio.name} differ and {why}:\n"
                    + _what_differs(p, imp, diffs)
                    + f"\nKeep one side: `grtl import {p.drawio}` (draw.io wins) or "
                    f"`grtl export {p.yaml}` (YAML wins). The other side is kept as .bak."
                )
            action = "none"
        elif drawio_changed:
            imp = read_drawio(p)
            check_not_stale(p, state, imp)
            do_import(p, log, imp)
            action = "import"
        elif yaml_changed:
            do_export(p, log)
            action = "export"
        else:
            action = "import" if _modules_moved_on(p, log) else "none"
    if action != "export" and state.get("symbols", "") != _symbols_used(p):
        do_export(p, log)  # both sides are in step now: draw it with the new symbols
        action = action if action == "import" else "export"
    _save_state(p)
    return action


def _modules_moved_on(p: Paths, log: Log) -> bool:
    """Neither side was edited. If the YAML does not fit the modules any more but the
    refreshed diagram does (e.g. an unused output is gone), take it from there."""
    try:
        resolve_yaml(p)
        return False
    except ERRORS:
        pass
    try:
        imp = read_drawio(p)
    except ERRORS:
        return False  # needs a person: the YAML's own errors say what to do
    do_import(p, log, imp)
    return True


def prepare_open(p: Paths, log: Log) -> None:
    """Before the diagram is opened: bring it up to date with the YAML. Never the other
    way round (that is `generate`), and never over edits that are not converted yet."""
    refresh_diagram(p, log)
    state, cur = _load_state(p), _hashes(p)
    yaml_changed = (cur["yaml"], cur["layout"]) != (state.get("yaml"), state.get("layout"))
    in_step = cur["drawio"] == state.get("drawio")
    new_look = bool(state) and state.get("symbols", "") != _symbols_used(p)
    if cur["drawio"] is None or (in_step and (yaml_changed or new_look)):
        do_export(p, log)
        _save_state(p)
    elif cur["yaml"] is None:
        log(f"note: {p.drawio.name} is not converted yet")
    elif cur["drawio"] != state.get("drawio"):
        if yaml_changed and not same_as_yaml(p, read_drawio(p)):  # e.g. a fresh clone
            _save_state(p)
        else:
            log(f"note: {p.drawio.name} has edits that are not converted yet"
                + (f", and {p.yaml.name} changed too" if yaml_changed and state else ""))
    if p.yaml.exists():
        write_library(p, log)


def generate(p: Paths, out_dir: Path, log: Log) -> Path:
    """YAML -> SV, then check the result with slang."""
    res, lib = resolve_yaml(p)
    out = out_dir / f"{res.design.top}.sv"
    sv = generate_sv(res, p.yaml.name)
    problems = lib.check_top(sv, str(out), res.design.top)
    if problems:
        raise SyncError("generated SV does not compile cleanly:\n" + "\n".join(f"  {x}" for x in problems))
    out_dir.mkdir(parents=True, exist_ok=True)
    if not out.exists() or out.read_text() != sv:
        out.write_text(sv)
        log(f"generate: {out}")
    else:
        log(f"generate: {out} (unchanged)")
    parts: list[Path] = []
    for name in sorted({n.module for n in res.design.instances.values()} & set(lib.builtin)):
        part, sv = out_dir / "grtl_parts" / f"{name}.sv", lib.builtin[name].read_text()
        part.parent.mkdir(exist_ok=True)
        if not part.exists() or part.read_text() != sv:
            part.write_text(sv)
            log(f"generate: {part}")
        parts.append(part)
    declared, _ = stubs_of(res.design)
    for name, s in declared.items():
        users = ", ".join(n for n, x in res.design.instances.items() if x.kind == "stub" and x.module == name)
        if name in lib.written:
            log(f"warning: {users}: '{name}' is written by now (it is in the file list): make it kind: block")
            continue
        stub, sv = out_dir / "grtl_stubs" / f"{name}.sv", stub_sv(s, p.yaml.name)
        stub.parent.mkdir(exist_ok=True)
        if not stub.exists() or stub.read_text() != sv:
            stub.write_text(sv)
            log(f"generate: {stub}")
        log(f"warning: {users}: '{name}' is a stub")
        parts.append(stub)
    fl = out_dir / f"{res.design.top}.f"
    text = filelist_text(lib.filelist, out_dir, out, p.yaml.name, parts)
    if not fl.exists() or fl.read_text() != text:
        fl.write_text(text)
        log(f"generate: {fl}")
    return out


def filelist_text(lower: Filelist, out_dir: Path, top_sv: Path, origin: str, parts: list[Path]) -> str:
    """<top>.f next to the generated SV: the lower modules (from the design's file
    list, flattened) and the generated top, relative to the list itself, so that
    any simulator or synthesis flow can read it with -f."""
    base = out_dir.resolve()

    def rel(path: Path) -> str:
        return Path(os.path.relpath(path.resolve(), base)).as_posix()

    lines = [f"// {top_sv.stem}: generated by graphical-rtl from {origin}. Do not edit."]
    lines += [f"+incdir+{rel(d)}" for d in lower.incdirs]
    lines += [f"+define+{d}" for d in lower.defines]
    lines += [rel(f) for f in [*lower.files, *parts]]
    lines.append(rel(top_sv))
    return "\n".join(lines) + "\n"


def run_check(path: Path, out_dir: Path, log: Log) -> None:
    """For CI: everything is valid and in step. Writes nothing but the generated SV."""
    p = Paths.for_design(path)
    problems: list[str] = []
    res, lib = resolve_yaml(p)
    log(f"check: {p.yaml.name}: valid ({len(res.design.nodes)} nodes, {len(res.sinks)} wires)")
    if not p.drawio.exists():
        problems.append(f"{p.drawio.name} does not exist (run `grtl generate`)")
    else:
        try:
            imp = read_drawio(p)
            for w in imp.warnings:
                log(f"warning: {w}")
            diffs = same_as_yaml(p, imp)
        except SyncError as e:
            diffs = [str(e)]
        if diffs:
            problems.append(f"{p.drawio.name} and the YAML files are not in step (run `grtl generate`):\n"
                            + "\n".join(f"  {d}" for d in diffs))
        else:
            log(f"check: {p.drawio.name}: in step with the YAML")
    lib_file = p.base / f"{p.stem}.lib.xml"
    text = build_library(lib, res.design.filelist, res.design.logic_modules, res.design.top)
    if not lib_file.exists() or not same_library(lib_file.read_text(), text):
        problems.append(f"{lib_file.name} is out of date (run `grtl generate`)")
    try:
        generate(p, out_dir, log)
    except SyncError as e:
        problems.append(str(e))
    if problems:
        raise SyncError("\n".join(problems))
    log("check: ok")


def write_library(p: Paths, log: Log) -> Path:
    """<top>.lib.xml: draw.io shapes for the modules in the file list (kept up to date)."""
    design = load_design(p.yaml)
    lib = library_for(p, design)
    out = p.base / f"{p.stem}.lib.xml"
    text = build_library(lib, design.filelist, design.logic_modules, design.top)
    if not out.exists() or not same_library(out.read_text(), text):
        out.write_text(text)
        log(f"library: {out.name} ({len(lib.modules)} modules)")
    return out


def library_of(path: Path) -> SvLibrary:
    """The modules of a design, or of a file list that has no design yet. The design may
    be unfinished: what it connects does not matter here."""
    if path.suffix == ".f":
        return SvLibrary.from_filelist(path)
    p = Paths.for_design(path)
    if not p.yaml.exists() and not p.drawio.exists():
        raise SyncError(f"no such design: neither {p.yaml} nor {p.drawio} exists")
    if not p.yaml.exists():
        sources = sources_of(p.drawio.read_text())
        return SvLibrary.load(p.base, sources[0] if sources else "")
    return library_for(p, load_design(p.yaml))


def show_modules(path: Path, only: list[str], log: Log) -> None:
    lib = library_of(path)
    unknown = [m for m in only if m not in lib.modules]
    if unknown:
        raise SyncError("\n".join(
            f"'{m}' cannot be used: {lib.module_error(m)}" if lib.module_error(m)
            else f"no module '{m}'" + did_you_mean(m, lib.modules, "modules", hide=lib.builtin) for m in unknown))
    for line in list_modules(lib, only):
        log(line)


def new_design(path: Path, filelist: Path | None, logic: list[str], log: Log) -> Paths:
    """Start a design: <top>.yaml with nothing in it yet but the parts to draw with."""
    p = Paths.for_design(path)
    for f in (p.yaml, p.drawio):
        if f.exists():
            raise SyncError(f"{f} already exists")
    if not p.base.is_dir():
        raise SyncError(f"{p.base} is not a directory")
    if filelist is None:
        found = sorted(p.base.glob("*.f"))
        if len(found) > 1:
            raise SyncError("which file list has the lower modules? Use --filelist "
                            f"(found {', '.join(f.name for f in found)})")
        filelist = found[0] if found else None
    rel = (Path(os.path.relpath(filelist.resolve(), p.base.resolve())).as_posix()
           if filelist is not None else "")
    design = Design.model_validate({"top": p.stem, "filelist": rel, "logic_modules": logic})
    resolve(design, library_for(p, design))
    write(p.yaml, {k: v for k, v in (("top", p.stem), ("filelist", rel), ("logic_modules", logic)) if v},
          YAML_HEADER)
    log(f"new: {p.yaml} ({'parts from ' + rel if rel else 'built-in parts only: no file list'})")
    return p


def add_symbols(p: Paths, modules: list[str], log: Log) -> Path:
    """Draw modules in the project's symbols file (made if there is none)."""
    if p.drawio.exists() and _load_state(p).get("drawio") != _sha(p.drawio):
        raise SyncError(f"{p.drawio.name} has edits that are not converted yet: run `grtl generate {p.yaml}` first")
    design = load_design(p.yaml)
    name = design.symbols or "symbols.drawio"
    path = p.base / name
    plain = SvLibrary.load(p.base, design.filelist)
    unknown = [m for m in modules if m not in plain.modules]
    if unknown:
        raise SyncError("\n".join(f"no module '{m}'" + did_you_mean(m, plain.modules, "modules", hide=plain.builtin)
                                  for m in unknown))
    old = path.read_text() if path.exists() else None
    if old is not None:
        read_drawings(old)
    logic = {m for m in plain.modules if m in plain.builtin or logic_module(design, m)}
    text, added = write_symbols(old, plain, modules or sorted(set(plain.modules) - set(plain.builtin)), logic)
    if text != old:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    log(f"symbols: {path}" + (f": added {', '.join(added)}" if added else ""))
    if not design.symbols:
        write(p.yaml, design_to_data(design.model_copy(update={"symbols": name})), YAML_HEADER)
        log(f"symbols: {p.yaml.name}: symbols: {name}")
    if p.drawio.exists():
        do_export(p, log)
        _save_state(p)
    return path


def run_generate(path: Path, out_dir: Path, log: Log, tidy: bool = False) -> Path:
    """tidy: also draw the diagram again (wires routed anew, everything where it is)."""
    p = Paths.for_design(path)
    saved = p.drawio.stat().st_mtime if p.drawio.exists() else 0.0
    sync(p, log)
    if tidy:
        do_export(p, log, redraw=True)
        _save_state(p)
    write_library(p, log)
    _write_bits(p, log)
    if 0 < p.drawio.stat().st_mtime - saved < 6:  # draw.io looks every 5 s, and takes the first change for its own
        log(f"note: {p.drawio.name} was rewritten right after it was saved: if draw.io does not say so, reopen it")
    return generate(p, out_dir, log)


def _write_bits(p: Paths, log: Log) -> None:
    """The inputs of a concat that was drawn (or whose widths changed) say which bits they are."""
    if not load_design(p.yaml).nodes.keys() - load_design(p.yaml).instances.keys():
        return
    res, _lib = resolve_yaml(p)
    old = p.drawio.read_text()
    text = mark_bits(old, res)
    if text != old:
        p.drawio.write_text(text)
        log(f"update: {p.drawio.name}: the bits of the concats")
        _save_state(p)


def run_diff(path: Path, out_dir: Path, log: Log, rev: str = "HEAD", base: Path | None = None,
             png: bool = False) -> list[Change]:
    """Review: what changed since `rev` (or the file `base`), with a marked-up diagram."""
    p = Paths.for_design(path)
    if base is not None:
        old = load_design(base)
        since = base.name
    else:
        if shutil.which("git") is None:
            raise SyncError("git is not installed: compare with a file instead (--base old.yaml)")
        r = subprocess.run(["git", "-C", str(p.base), "show", f"{rev}:./{p.yaml.name}"],
                           capture_output=True, text=True)
        if r.returncode != 0:
            raise SyncError(f"cannot read {p.yaml.name} at {rev}: {r.stderr.strip()}")
        old = load_design_text(r.stdout, f"{rev}:{p.yaml.name}")
        since = rev
    res, _lib = resolve_yaml(p)
    changes = diff_designs(old, res.design)
    for c in changes:
        log(str(c))
    if not changes:
        log(f"no changes since {since}")
    text, lay = export_drawio(res, load_layout(p.layout), p.drawio.read_text() if p.drawio.exists() else "")
    t = lay.title
    anchor = (t.x + 340, t.y) if t is not None else (0.0, -120.0)
    marked = annotate(text, old, res.design, changes, f"{res.design.top}: changes since {since}", anchor)
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"{p.stem}.diff.drawio"
    out.write_text(marked)
    log(f"diff: {out}")
    if png:
        exe = shutil.which("drawio")
        if exe is None:
            log("diff: draw.io CLI not found, no PNG")
        else:
            img = out.with_suffix(".png")
            subprocess.run([exe, "-x", "-f", "png", "-s", "1", "-o", str(img), str(out)],
                           capture_output=True, check=False, timeout=300)
            log(f"diff: {img}" if img.exists() else "diff: PNG export failed")
    return changes


def force(path: Path, direction: str, log: Log, relayout: bool = False) -> None:
    p = Paths.for_design(path)
    if direction == "import":
        refresh_diagram(p, log, annotate=True)
    state, cur = _load_state(p), _hashes(p)
    files = {"yaml": p.yaml, "layout": p.layout} if direction == "import" else {"drawio": p.drawio}
    # Edits that the other side does not have yet are about to be lost.
    unsynced = {k: f.read_bytes() for k, f in files.items()
                if cur[k] is not None and cur[k] != state.get(k)}
    if direction == "import":
        do_import(p, log)
        _write_bits(p, log)
    else:
        do_export(p, log, relayout, redraw=True)
    for k, old in unsynced.items():
        if files[k].read_bytes() != old:
            bak = files[k].with_name(files[k].name + ".bak")
            bak.write_bytes(old)
            log(f"note: {files[k].name} had edits that were not converted: kept as {bak.name}")
    _save_state(p)


ERRORS = (SyncError, DesignError, YamlError, SvError, ImportFailed)

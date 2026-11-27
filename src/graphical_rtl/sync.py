"""Keeping <top>.yaml / <top>.layout.yaml and <top>.drawio in step, and generating SV.

The hashes of the three files after the last sync are kept in
`.<top>.sync.json`. Whichever side changed since then is converted to the other.
If both changed, the draw.io side is imported in memory and compared with the
YAML; if they differ, nothing is written and an error explains what to do.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from .check import DesignError, Resolved, resolve
from .export import auto_layout, export_drawio
from .generate import generate_sv
from .importer import ImportFailed, Imported, import_drawio
from .library import build_library
from .schema import Design, Layout, design_to_data, layout_to_data
from .svlib import SvError, SvLibrary
from .yamlio import YamlError, load, load_design, load_layout, write

Log = Callable[[str], None]

YAML_HEADER = """\
# Connections (source of truth). Edit this file or the .drawio diagram, then
# `make generate`. See docs/usage.md for the format.
"""
LAYOUT_HEADER = """\
# Layout of the .drawio diagram (positions, wire bends, decorations).
# Written by graphical-rtl; usually edited through draw.io.
# rules: how export draws the diagram. Edit freely, then `make generate`
# (`make relayout` to place everything again). See docs/usage.md.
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
    p.state.write_text(json.dumps(_hashes(p), indent=2) + "\n")


def _load_state(p: Paths) -> dict[str, str | None]:
    try:
        data: object = json.loads(p.state.read_text())
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    items = cast(dict[str, object], data).items()
    return {k: v for k, v in items if isinstance(v, str)}


def library_for(p: Paths, design: Design) -> SvLibrary:
    return SvLibrary.from_filelist(p.base / design.filelist)


def resolve_yaml(p: Paths) -> tuple[Resolved, SvLibrary]:
    design = load_design(p.yaml)
    if design.top != p.stem:
        raise SyncError(f"{p.yaml}: file name must be {design.top}.yaml (top is '{design.top}')")
    lib = library_for(p, design)
    return resolve(design, lib), lib


# ---------------------------------------------------------------------------
# One-way conversions
# ---------------------------------------------------------------------------


def do_export(p: Paths, log: Log, relayout: bool = False) -> None:
    """YAML -> draw.io. relayout: forget positions and bends (keep rules, decorations)."""
    res, _lib = resolve_yaml(p)
    layout = load_layout(p.layout)
    if relayout:
        layout = Layout(rules=layout.rules, decorations=layout.decorations, pages=layout.pages)
    text, lay = export_drawio(res, layout)
    old = p.drawio.read_text() if p.drawio.exists() else None
    if text != old:
        p.drawio.write_text(text)
    write(p.layout, layout_to_data(lay), LAYOUT_HEADER)
    log(f"export: {p.yaml.name} -> {p.drawio.name}")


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
    try:
        return import_drawio(p.drawio.read_text(), p.base)
    except ImportFailed as e:
        raise SyncError(f"{p.drawio}: cannot import:\n" + "\n".join(f"  {m}" for m in e.messages)) from e


def do_import(p: Paths, log: Log, imp: Imported | None = None) -> None:
    imp = imp or read_drawio(p)
    if imp.design.top != p.stem:
        raise SyncError(f"{p.drawio}: top is '{imp.design.top}' but the file is {p.drawio.name}")
    data = design_to_data(imp.design)
    if p.yaml.exists():
        data = _ordered_like(data, load(p.yaml))
    write(p.yaml, data, YAML_HEADER)
    write(p.layout, layout_to_data(imp.layout), LAYOUT_HEADER)
    log(f"import: {p.drawio.name} -> {p.yaml.name}, {p.layout.name}")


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


# ---------------------------------------------------------------------------
# make generate
# ---------------------------------------------------------------------------


def sync(p: Paths, log: Log) -> str:
    """Bring both sides in step. Returns what was done."""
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
                    + "\n".join(f"  {d}" for d in diffs)
                    + f"\nKeep one side: `grtl import {p.drawio}` (draw.io wins) or "
                    f"`grtl export {p.yaml}` (YAML wins)."
                )
            action = "none"
        elif drawio_changed:
            do_import(p, log)
            action = "import"
        elif yaml_changed:
            do_export(p, log)
            action = "export"
        else:
            action = "none"
    _save_state(p)
    return action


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
    return out


def write_library(p: Paths, log: Log) -> Path:
    """<top>.lib.xml: draw.io shapes for the modules in the file list (kept up to date)."""
    design = load_design(p.yaml)
    lib = library_for(p, design)
    out = p.base / f"{p.stem}.lib.xml"
    text = build_library(lib, design.filelist, design.logic_modules, design.top)
    if not out.exists() or out.read_text() != text:
        out.write_text(text)
        log(f"library: {out.name} ({len(lib.modules)} modules)")
    return out


def run_generate(path: Path, out_dir: Path, log: Log) -> Path:
    p = Paths.for_design(path)
    sync(p, log)
    write_library(p, log)
    return generate(p, out_dir, log)


def force(path: Path, direction: str, log: Log, relayout: bool = False) -> None:
    p = Paths.for_design(path)
    if direction == "import":
        do_import(p, log)
    else:
        do_export(p, log, relayout)
    _save_state(p)


ERRORS = (SyncError, DesignError, YamlError, SvError, ImportFailed)

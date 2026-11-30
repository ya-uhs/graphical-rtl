# ruamel.yaml has no type information: unknown-type reports are expected here.
# pyright: reportUnknownMemberType=false, reportUnknownVariableType=false, reportUnknownArgumentType=false
"""YAML reading/writing.

Writing *updates* the existing file instead of replacing it: keys that still
exist keep their comments, order and flow style, so importing from draw.io does
not wipe out what people (or AI) wrote in the YAML.
"""

from __future__ import annotations

import io
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any, cast

from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedMap, CommentedSeq

from .schema import Design, Layout


class YamlError(Exception):
    pass


def _yaml() -> YAML:
    y = YAML()  # round-trip mode
    y.indent(mapping=2, sequence=4, offset=2)
    y.width = 4096
    y.preserve_quotes = True
    y.allow_duplicate_keys = False
    return y


def load(path: Path) -> Any:
    try:
        return _yaml().load(path.read_text())
    except Exception as e:  # ruamel raises many kinds (duplicate keys, syntax)
        raise YamlError(f"{path}: {e}{_quote_hint(e)}") from e


def _quote_hint(e: Exception) -> str:
    """Bits of a signal are the usual reason for a syntax error: [ ] mean a list in YAML."""
    mark = getattr(e, "problem_mark", None)
    buf = getattr(mark, "buffer", None)
    line = buf.split("\n")[mark.line] if isinstance(buf, str) and mark is not None else ""
    m = re.search(r"(?<![\"'\w.~])~?[A-Za-z_][\w.]*\[[^\]\"']*\](?:[\w.]|\[[^\]]*\])*", line)
    return f"\nput bits in quotes: \"{m.group(0)}\"" if m else ""


def load_design(path: Path) -> Design:
    try:
        text = path.read_text()
    except OSError as e:
        raise YamlError(f"cannot read {path}: {e.strerror}") from e
    return load_design_text(text, str(path))


def load_design_text(text: str, name: str) -> Design:
    try:
        data = _yaml().load(text)
    except Exception as e:
        raise YamlError(f"{name}: {e}{_quote_hint(e)}") from e
    try:
        return Design.model_validate(_plain(data))
    except Exception as e:
        raise YamlError(f"{name}: {e}") from e


def load_layout(path: Path) -> Layout:
    if not path.exists():
        return Layout()
    data = load(path)
    try:
        return Layout.model_validate(_plain(data) or {})
    except Exception as e:
        raise YamlError(f"{path}: {e}") from e


def _plain(v: Any) -> Any:
    if isinstance(v, Mapping):
        m = cast(Mapping[Any, Any], v)
        return {str(k): _plain(x) for k, x in m.items()}
    if isinstance(v, list):
        return [_plain(x) for x in cast(list[Any], v)]
    if isinstance(v, str):
        return str(v)
    return v


def _flow_map(d: Mapping[str, Any]) -> CommentedMap:
    m = CommentedMap(d)
    m.fa.set_flow_style()
    return m


def _merge(old: Any, new: Any, flow_depth: int | None) -> Any:
    """Return `new`, reusing containers (and their comments) from `old`."""
    if isinstance(new, Mapping):
        newm = cast(Mapping[str, Any], new)
        if isinstance(old, CommentedMap):
            for k in [k for k in old if k not in newm]:
                del old[k]
            for k, v in newm.items():
                if k in old:
                    old[k] = _merge(old[k], v, None if flow_depth is None else flow_depth - 1)
                else:
                    old[k] = _fresh(v, None if flow_depth is None else flow_depth - 1)
            return old
        return _fresh(newm, flow_depth)
    if isinstance(new, list):
        newl = cast(list[Any], new)
        if isinstance(old, CommentedSeq) and len(old) == len(newl):
            for i, v in enumerate(newl):
                old[i] = _merge(old[i], v, None if flow_depth is None else flow_depth - 1)
            return old
        return _fresh(newl, flow_depth)
    if old == new and type(old) is type(new):
        return old  # keep quoting style
    if isinstance(new, str) and isinstance(old, str) and str(old) == new:
        return old
    return new


def _fresh(v: Any, flow_depth: int | None) -> Any:
    if isinstance(v, Mapping):
        m = cast(Mapping[str, Any], v)
        items = {k: _fresh(x, None if flow_depth is None else flow_depth - 1) for k, x in m.items()}
        return _flow_map(items) if flow_depth is not None and flow_depth <= 0 else CommentedMap(items)
    if isinstance(v, list):
        seq = CommentedSeq([_fresh(x, None if flow_depth is None else flow_depth - 1) for x in cast(list[Any], v)])
        if flow_depth is not None and flow_depth <= 0:
            seq.fa.set_flow_style()
        return seq
    return v


# Which sub-trees are written in flow style ({a: 1}) when created fresh.
_FLOW_RULES: dict[str, int] = {
    "ports": 1,  # ports: {clk: {dir: input}}
    "params": 0,
    "parameters": 1,
    "nodes": 1,
    "consts": 1,
    "wires": 1,
    "labels": 1,
    "title": 0,
    "rules": 1,
}


def _apply_flow(old: Any, new: Mapping[str, Any]) -> Any:
    root = old if isinstance(old, CommentedMap) else CommentedMap()
    for k in [k for k in root if k not in new]:
        del root[k]
    for k, v in new.items():
        depth = _FLOW_RULES.get(k)
        if k == "nodes" and isinstance(v, Mapping):
            # nodes: block style per node; params/connect inside follow their own rules
            nodes_old = root.get(k) if isinstance(root.get(k), CommentedMap) else CommentedMap()
            nodes_new = cast(Mapping[str, Any], v)
            if "kind" in next(iter(nodes_new.values()), {}):  # design nodes
                assert isinstance(nodes_old, CommentedMap)
                for nk in [nk for nk in nodes_old if nk not in nodes_new]:
                    del nodes_old[nk]
                for nk, nv in nodes_new.items():
                    nodes_old[nk] = _merge_node(nodes_old.get(nk), cast(Mapping[str, Any], nv))
                root[k] = nodes_old
                continue
        if k in root:
            root[k] = _merge(root[k], v, depth)
        elif k == "rules":  # settings go first, also when added to an older file
            root.insert(0, k, _fresh(v, depth))
        else:
            root[k] = _fresh(v, depth)
    return root


def _merge_node(old: Any, new: Mapping[str, Any]) -> Any:
    m = old if isinstance(old, CommentedMap) else CommentedMap()
    for k in [k for k in m if k not in new]:
        del m[k]
    for k, v in new.items():
        depth = 0 if k in ("params", "unused", "inputs") else None
        if k in m:
            m[k] = _merge(m[k], v, depth)
        else:
            m[k] = _fresh(v, depth)
    return m


Renames = Mapping[str, Mapping[str, str]]  # section ("ports", "nodes") -> old key -> new key


def rename_keys(doc: Any, renames: Renames) -> None:
    """Rename keys where they stand, with their comments."""
    for section, names in renames.items():
        m = doc.get(section) if isinstance(doc, CommentedMap) else None
        if not isinstance(m, CommentedMap):
            continue
        todo = {a: b for a, b in names.items() if a in m}
        if any(b in m and b not in todo for b in todo.values()):
            continue  # the new name is taken by something else: not a rename
        items = [(todo.get(k, k), v) for k, v in m.items()]
        comments = {todo.get(k, k): c for k, c in m.ca.items.items()}
        for k in list(m):
            del m[k]
        for k, v in items:
            m[k] = v
        m.ca.items.clear()
        m.ca.items.update(comments)


def dump_text(data: Mapping[str, Any], old_text: str | None = None, header: str = "",
              renames: Renames | None = None) -> str:
    y = _yaml()
    old = y.load(old_text) if old_text else None
    rename_keys(old, renames or {})
    doc = _apply_flow(old, data)
    buf = io.StringIO()
    if header and not old_text:
        buf.write(header)
    y.dump(doc, buf)
    return buf.getvalue()


def write(path: Path, data: Mapping[str, Any], header: str = "", renames: Renames | None = None) -> bool:
    """Write YAML, preserving comments of an existing file. Returns True if changed."""
    old_text = path.read_text() if path.exists() else None
    text = dump_text(data, old_text, header, renames)
    if text == old_text:
        return False
    path.write_text(text)
    return True

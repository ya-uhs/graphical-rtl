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
        text = path.read_text(encoding="utf-8")
    except OSError as e:
        raise YamlError(f"cannot read {path}: {e.strerror}") from e
    return _load_text(text, str(path))


def _load_text(text: str, name: str) -> Any:
    try:
        return _yaml().load(text)
    except Exception as e:  # ruamel raises many kinds (duplicate keys, syntax)
        raise YamlError(f"{name}: {e}{_quote_hint(e)}") from e


def _quote_hint(e: Exception) -> str:
    """Bits of a signal are the usual reason for a syntax error: [ ] mean a list in YAML."""
    mark = getattr(e, "problem_mark", None)
    buf = getattr(mark, "buffer", None)
    line = buf.split("\n")[mark.line] if isinstance(buf, str) and mark is not None else ""
    m = re.search(r"(?<![\"'\w.~])~?[A-Za-z_][\w.]*\[[^\]\"']*\](?:[\w.]|\[[^\]]*\])*", line)
    return f"\nput bits in quotes: \"{m.group(0)}\"" if m else ""


def load_design(path: Path) -> Design:
    return _design(load(path), str(path))


def load_design_text(text: str, name: str) -> Design:
    return _design(_load_text(text, name), name)


def _design(data: Any, name: str) -> Design:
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


def _merge(old: Any, new: Any, flow_depth: int | None) -> Any:
    """Return `new`, reusing containers (and their comments) from `old`."""
    inner = None if flow_depth is None else flow_depth - 1
    if isinstance(new, Mapping) and isinstance(old, CommentedMap):
        newm = cast(Mapping[str, Any], new)
        _drop(old, newm)
        for k, v in newm.items():
            old[k] = _merge(old[k], v, inner) if k in old else _fresh(v, inner)
        return old
    if isinstance(new, list) and isinstance(old, CommentedSeq) and len(old) == len(cast(list[Any], new)):
        for i, v in enumerate(cast(list[Any], new)):
            old[i] = _merge(old[i], v, inner)
        return old
    if isinstance(new, Mapping | list):
        return _fresh(new, flow_depth)
    if old == new and type(old) is type(new):
        return old  # keep quoting style
    if isinstance(new, str) and isinstance(old, str) and str(old) == new:
        return old
    return new


def _drop(old: CommentedMap, new: Mapping[str, Any]) -> None:
    for k in [k for k in old if k not in new]:
        del old[k]


def _fresh(v: Any, flow_depth: int | None) -> Any:
    inner = None if flow_depth is None else flow_depth - 1
    if isinstance(v, Mapping):
        out = CommentedMap({k: _fresh(x, inner) for k, x in cast(Mapping[str, Any], v).items()})
    elif isinstance(v, list):
        out = CommentedSeq([_fresh(x, inner) for x in cast(list[Any], v)])
    else:
        return v
    if flow_depth is not None and flow_depth <= 0:
        out.fa.set_flow_style()
    return out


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
    _drop(root, new)
    for k, v in new.items():
        depth = _FLOW_RULES.get(k)
        if k == "nodes" and isinstance(v, Mapping):
            # nodes: block style per node; params/connect inside follow their own rules
            nodes_old = root.get(k) if isinstance(root.get(k), CommentedMap) else CommentedMap()
            nodes_new = cast(Mapping[str, Any], v)
            if "kind" in next(iter(nodes_new.values()), {}):  # design nodes
                assert isinstance(nodes_old, CommentedMap)
                _drop(nodes_old, nodes_new)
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
    _drop(m, new)
    for k, v in new.items():
        depth = 0 if k in ("params", "unused", "inputs") else None
        m[k] = _merge(m[k], v, depth) if k in m else _fresh(v, depth)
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


def write(path: Path, data: Mapping[str, Any], header: str = "", renames: Renames | None = None) -> None:
    """Write YAML, preserving comments of an existing file."""
    old_text = path.read_text(encoding="utf-8") if path.exists() else None
    text = dump_text(data, old_text, header, renames)
    if text != old_text:
        path.write_text(text, encoding="utf-8")

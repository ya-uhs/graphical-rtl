"""draw.io's own logic gates (Electrical / Logic Gates): not parts, but easily taken for
them. They have no pins and nothing that says what they are; say what to use instead."""

from __future__ import annotations

from .drawio import Cell
from .gates import ORDER, PREFIX

_SHAPES = "mxgraph.electrical.logic_gates."
_NEGATED = {"and": "nand", "or": "nor", "xor": "xnor"}
_OTHER = {"inverter": "not", "inverter_2": "not", "d_type_flip-flop": "dff"}


def standard_hint(c: Cell | None) -> str:
    """What to use instead of one of draw.io's gates ("" if the shape is not one)."""
    shape = c.style.get("shape", "") if c is not None else ""
    if c is None or c.grtl is not None or not shape.startswith(_SHAPES):
        return ""
    name = shape.removeprefix(_SHAPES)
    if name == "logic_gate":
        name = c.style.get("operation", "and")
        name = _NEGATED.get(name, name) if c.style.get("negating") == "1" else name
    part = PREFIX + _OTHER.get(name, name)
    use = f"{part} of" if part in ORDER else "a part of"
    return f"draw.io's own '{name}' is only a drawing: use {use} 'graphical-rtl' in the shape panel (grtl setup)"

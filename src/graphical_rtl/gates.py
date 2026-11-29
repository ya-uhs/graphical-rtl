"""Built-in parts: small SV modules that come with graphical-rtl (parts/*.sv), and the
shapes of those that have a usual symbol. The shape is only looks: what a block is, is
its `module`, as for any other block."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path

from .drawio import PIN, PITCH, STYLE, merge_style

PARTS_DIR = Path(__file__).parent / "parts"
PREFIX = "grtl_"


@dataclass(frozen=True)
class Symbol:
    """How a module is drawn, if not as a plain block."""

    style: str
    w: int
    h: int
    # (port, top edge of its pin relative to the shape). Inputs are on the left edge,
    # outputs on the right one.
    rows: tuple[tuple[str, int], ...]
    label: str = "%instance%"
    # Ports whose name is not shown.
    hidden: frozenset[str] = frozenset()
    below: int = 20  # room for a label under the shape

    def fit(self, ins: Sequence[str], outs: Sequence[str]) -> Symbol:
        """For exactly these ports: pins that are missing go to free places."""
        rows = {p: y for p, y in self.rows if p in ins or p in outs}
        h = self.h
        for side in (ins, outs):
            taken = {rows[p] for p in side if p in rows}
            y = PITCH - PIN // 2
            for p in side:
                if p in rows:
                    continue
                while y in taken:
                    y += PITCH
                rows[p] = y
                taken.add(y)
                h = max(h, y + PIN + 11)
        return replace(self, rows=tuple(rows.items()), h=h)


_LOGIC = "shape=mxgraph.electrical.logic_gates.logic_gate;operation="
_NEG = "negating=1;negSize=0.15;"


def _gate2(style: str) -> Symbol:
    return Symbol(merge_style(STYLE["gate"], style), 60, 40, (("a", 5), ("b", 25), ("y", 15)),
                  hidden=frozenset("aby"))


GATES: dict[str, Symbol] = {
    "grtl_and": _gate2(f"{_LOGIC}and;"),
    "grtl_or": _gate2(f"{_LOGIC}or;"),
    "grtl_xor": _gate2(f"{_LOGIC}xor;"),
    "grtl_nand": _gate2(f"{_LOGIC}and;{_NEG}"),
    "grtl_nor": _gate2(f"{_LOGIC}or;{_NEG}"),
    "grtl_xnor": _gate2(f"{_LOGIC}xor;{_NEG}"),
    "grtl_not": Symbol(merge_style(STYLE["gate"], "shape=mxgraph.electrical.logic_gates.inverter_2;"), 60, 40,
                       (("a", 15), ("y", 15)), hidden=frozenset("ay")),
    "grtl_mux2": Symbol(merge_style(STYLE["gate"], "shape=trapezoid;perimeter=none;direction=south;size=0.2;"),
                        60, 80, (("d0", 15), ("d1", 35), ("sel", 55), ("y", 35))),
}
# The order in which they are offered (any others follow).
ORDER = ("grtl_and", "grtl_or", "grtl_not", "grtl_nand", "grtl_nor", "grtl_xor", "grtl_xnor",
         "grtl_mux2", "grtl_dff", "grtl_dff_arn", "grtl_dff_arne")


def builtin_files() -> dict[str, Path]:
    return {f.stem: f for f in sorted(PARTS_DIR.glob(f"{PREFIX}*.sv"))}


def builtin_symbol(module: str, ports: Sequence[str]) -> Symbol | None:
    """The symbol of a built-in part (a module of the same name with other ports, from
    the design's own file list, is an ordinary block)."""
    s = GATES.get(module)
    return s if s is not None and {p for p, _ in s.rows} == set(ports) else None


def default_instance(module: str) -> str:
    """Name of a part that has not been given one: `generate` replaces the "?"."""
    return f"u_{module.removeprefix(PREFIX)}?"

"""Built-in parts: small SV modules that come with graphical-rtl (parts/*.sv), and the
shapes of those that have a usual symbol. The shape is only looks: what a block is, is
its `module`, as for any other block."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

PARTS_DIR = Path(__file__).parent / "parts"
PREFIX = "grtl_"


@dataclass(frozen=True)
class Gate:
    style: str
    w: int
    h: int
    # Top edges of the pins, relative to the shape.
    ins: tuple[int, ...]
    outs: tuple[int, ...]
    pin_names: bool = False


_LOGIC = "shape=mxgraph.electrical.logic_gates.logic_gate;operation="
_NEG = "negating=1;negSize=0.15;"


def _gate2(style: str) -> Gate:
    return Gate(style, 60, 40, (5, 25), (15,))


GATES: dict[str, Gate] = {
    "grtl_and": _gate2(f"{_LOGIC}and;"),
    "grtl_or": _gate2(f"{_LOGIC}or;"),
    "grtl_xor": _gate2(f"{_LOGIC}xor;"),
    "grtl_nand": _gate2(f"{_LOGIC}and;{_NEG}"),
    "grtl_nor": _gate2(f"{_LOGIC}or;{_NEG}"),
    "grtl_xnor": _gate2(f"{_LOGIC}xor;{_NEG}"),
    "grtl_not": Gate("shape=mxgraph.electrical.logic_gates.inverter_2;", 60, 40, (15,), (15,)),
    "grtl_mux2": Gate("shape=trapezoid;perimeter=none;direction=south;size=0.2;", 60, 80,
                      (15, 35, 55), (35,), pin_names=True),
}
# The order in which they are offered (any others follow).
ORDER = ("grtl_and", "grtl_or", "grtl_not", "grtl_nand", "grtl_nor", "grtl_xor", "grtl_xnor",
         "grtl_mux2", "grtl_dff", "grtl_dffr", "grtl_dffre")


def builtin_files() -> dict[str, Path]:
    return {f.stem: f for f in sorted(PARTS_DIR.glob(f"{PREFIX}*.sv"))}


def gate_of(module: str, n_ins: int, n_outs: int) -> Gate | None:
    """The symbol of a module, if it has one (a module of the same name with other
    ports, from the design's own file list, is an ordinary block)."""
    g = GATES.get(module)
    return g if g is not None and (len(g.ins), len(g.outs)) == (n_ins, n_outs) else None


def default_instance(module: str) -> str:
    """Name of a part that has not been given one: `generate` replaces the "?"."""
    return f"u_{module.removeprefix(PREFIX)}?"

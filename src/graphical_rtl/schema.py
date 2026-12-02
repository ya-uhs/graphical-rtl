"""YAML schemas: the connection file (<top>.yaml) and the layout file (<top>.layout.yaml).

The connection file is the source of truth for the circuit. It is meant to be
edited by AI and reviewed by people (through the draw.io view):

    top: vpipe_top
    filelist: vpipe.f
    parameters: {H_ACTIVE: 16}
    ports:
      clk:    {dir: input}
      m_data: {dir: output, from: u_reg.q}
    nodes:
      u_reg:
        kind: logic
        module: lg_reg
        params: {W: 1}
        connect: {clk: clk, d: "~u_and.y"}

A wire is identified by its *sink* (the input side): "<instance>.<port>" for an
instance input, or "<port>" for a top-level output port. `connect` (and `from`
on output ports) maps each sink to exactly one source:

    cfg_en           top-level input port
    u_tpg.m_data     instance output pin
    u_cam.px.r       part of a signal: a field (.r), bits ([7:0]), or a field's bits
    ~u_and.y         inverted (bubble on the sink end)
    1'b0  8'hFF  '0  constant (sized literal, '0/'1, or pkg::ENUM_VALUE)

Nodes are a discriminated union on `kind`, so new node kinds (parameter, generate...)
can be added without changing existing files.
"""

from __future__ import annotations

import fnmatch
import re
from collections.abc import Container, Iterable, Mapping
from dataclasses import dataclass
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

IDENT = r"[A-Za-z_][A-Za-z0-9_]*"
IDENT_RE = re.compile(rf"{IDENT}\Z")

# Words that cannot be used as instance, port or net names.
SV_KEYWORDS = frozenset([
    "always", "always_comb", "always_ff", "always_latch", "and", "assign", "automatic", "begin", "bit", "break",
    "buf", "byte", "case", "casex", "casez", "cell", "chandle", "class", "clocking", "cmos", "config", "const",
    "constraint", "context", "continue", "cover", "default", "defparam", "design", "disable", "do", "edge",
    "else", "end", "endcase", "endclass", "endfunction", "endgenerate", "endinterface", "endmodule",
    "endpackage", "endtask", "enum", "event", "export", "extends", "extern", "final", "for", "force", "foreach",
    "forever", "fork", "function", "generate", "genvar", "if", "iff", "import", "initial", "inout", "input",
    "int", "integer", "interface", "join", "localparam", "logic", "longint", "macromodule", "module", "nand",
    "negedge", "nmos", "nor", "not", "or", "output", "package", "packed", "parameter", "pmos", "posedge",
    "primitive", "program", "pull0", "pull1", "pulldown", "pullup", "real", "realtime", "reg", "release",
    "repeat", "return", "rtran", "shortint", "shortreal", "signed", "small", "static", "string", "struct",
    "supply0", "supply1", "table", "task", "time", "tran", "tri", "tri0", "tri1", "triand", "trior", "trireg",
    "type", "typedef", "union", "unique", "unsigned", "use", "var", "virtual", "void", "wait", "wand", "weak0",
    "weak1", "while", "wire", "wor", "xnor", "xor",
])


def is_ident(name: str) -> bool:
    return bool(IDENT_RE.match(name)) and name not in SV_KEYWORDS


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


# ---------------------------------------------------------------------------
# Connection file
# ---------------------------------------------------------------------------

ParamValue = int | str


class TopPort(_Model):
    dir: Literal["input", "output"]
    # SV type of the port. None: taken from the pins it is wired to.
    type: str | None = None
    # Output ports only: what drives the port.
    from_: str | None = Field(default=None, alias="from")


class InstanceNodeBase(_Model):
    """A node that is an instance of a hand-written SV module."""

    module: str
    params: dict[str, ParamValue] = Field(default_factory=dict[str, ParamValue])
    # input port -> source
    connect: dict[str, str] = Field(default_factory=dict[str, str])
    # output ports that are intentionally left unconnected
    unused: list[str] = Field(default_factory=list[str])

    @field_validator("params")
    @classmethod
    def _canon_params(cls, v: dict[str, ParamValue]) -> dict[str, ParamValue]:
        return {k: canon_param_value(x) for k, x in v.items()}


class BlockNode(InstanceNodeBase):
    """A library block (stream processing etc.)."""

    kind: Literal["block"]


class LogicNode(InstanceNodeBase):
    """A tiny SV module standing in for simple logic (AND, MUX, FF ...)."""

    kind: Literal["logic"]


def parse_stub_port(text: str) -> tuple[str | None, str]:
    """(direction, type) of a stub's port: "input", "output [7:0]", "input pkg::t", or an
    interface port, "axis_if.slave" (no direction)."""
    t = " ".join(text.split())
    if re.fullmatch(r"\w+\.\w+", t):
        return None, t
    m = re.fullmatch(r"(input|output)\b ?(.*)", t)
    if m is None:
        raise ValueError(f"'{text}': a stub's port is 'input' or 'output' and a type, "
                         "e.g. 'input logic [7:0]'")
    kind = m.group(2)
    if not kind or kind.startswith(("[", "signed", "unsigned")):
        kind = f"logic {kind}".strip()
    if not re.fullmatch(r"[\w:$ ]+(?:\[[^\]]+\] ?)*", kind):
        raise ValueError(f"'{text}': '{kind}' is not a type")
    return m.group(1), kind


class StubNode(InstanceNodeBase):
    """A block whose module is not written yet: it declares its ports itself."""

    kind: Literal["stub"]
    # port -> "input logic [7:0]"
    ports: dict[str, str] = Field(default_factory=dict[str, str])

    @field_validator("ports")
    @classmethod
    def _canon_ports(cls, v: dict[str, str]) -> dict[str, str]:
        out: dict[str, str] = {}
        for k, text in v.items():
            if not is_ident(k):
                raise ValueError(f"'{k}' is not a port name")
            d, t = parse_stub_port(text)
            out[k] = f"{d} {t}" if d else t
        return out


class ConcatNode(_Model):
    """Signals joined to a wider one, like {a, b} in SV: the first input is the high end.
    It is not an instance; its pins are in1, in2, ... (from the top) and y."""

    kind: Literal["concat"]
    inputs: list[str] = Field(default_factory=list[str])

    @property
    def connect(self) -> dict[str, str]:
        """input pin -> source, as for an instance ("": not connected)"""
        return {f"in{i + 1}": s for i, s in enumerate(self.inputs) if s}

    @property
    def pins(self) -> list[str]:
        return [f"in{i + 1}" for i in range(len(self.inputs))]


CONCAT_OUT = "y"

InstanceNode = BlockNode | LogicNode | StubNode
AnyNode = InstanceNode | ConcatNode
Node = Annotated[AnyNode, Field(discriminator="kind")]
NODE_KINDS: tuple[str, ...] = ("block", "logic", "stub", "concat")


class SvStyle(_Model):
    """How the generated SV is written (never what it means)."""

    # Name of the net an instance output drives: {inst} and {port} are replaced.
    net_name: str = "{inst}__{port}"
    indent: int = Field(default=2, ge=1, le=8)
    # Line up declarations and connections in columns.
    align: bool = True
    # Instance parameters on one line, #(.W(1)), or one per line.
    params: Literal["inline", "multiline"] = "inline"
    # Put `default_nettype none before the module (and restore wire after it).
    default_nettype_none: bool = False
    # Comment lines at the top of the file; {top} and {source} are replaced.
    header: list[str] = Field(default_factory=list[str])

    @field_validator("net_name")
    @classmethod
    def _check_net_name(cls, v: str) -> str:
        if "{inst}" not in v or "{port}" not in v:
            raise ValueError("net_name must contain {inst} and {port}")
        try:
            sample = v.format(inst="u_a", port="b")
        except (KeyError, IndexError, ValueError) as e:
            raise ValueError(f"net_name: {e}") from e
        if not is_ident(sample):
            raise ValueError(f"net_name gives '{sample}', which is not an SV identifier")
        return v

    def net(self, inst: str, port: str) -> str:
        return self.net_name.format(inst=inst, port=port)


SV_FIELDS: tuple[str, ...] = tuple(SvStyle.model_fields)


class Design(_Model):
    top: str
    # File list of the lower-level modules (relative to the YAML file). Empty: the
    # design uses built-in parts only.
    filelist: str = ""
    # draw.io file with the project's own symbols (relative to the YAML file).
    symbols: str = ""
    # Globs of the modules drawn as logic nodes.
    logic_modules: list[str] = Field(default_factory=list[str])
    # How the generated SV is formatted.
    sv: SvStyle = Field(default_factory=SvStyle)
    parameters: dict[str, int] = Field(default_factory=dict[str, int])
    ports: dict[str, TopPort] = Field(default_factory=dict[str, TopPort])
    nodes: dict[str, Node] = Field(default_factory=dict[str, Node])

    @property
    def instances(self) -> dict[str, InstanceNode]:
        return {k: n for k, n in self.nodes.items() if not isinstance(n, ConcatNode)}


def canon_param_value(v: ParamValue) -> ParamValue:
    """draw.io stores every attribute as text: make "16" and 16 the same value."""
    if isinstance(v, str) and re.fullmatch(r"-?\d+", v.strip()):
        return int(v.strip())
    return v


PARAM_VALUE_RE = re.compile(
    rf"""(?x)
    {IDENT}(::{IDENT})?            # top parameter, or pkg::CONST
    | -?\d+                         # integer
    | \d*'[sS]?[bBoOdDhH][0-9a-fA-F_xXzZ?]+   # based literal
    | "[^"\\]*"                     # string
    """
)
# A calculation with top parameters: "W*2", "$clog2(DEPTH)+1".
EXPR_RE = re.compile(r"[\w$+\-*/() ]+")
_NAME_RE = re.compile(rf"(?<![\w$.:']){IDENT}(?!\w|\s*::)")


def names_in(text: str) -> list[str]:
    """The names an SV expression or type uses (not pkg::X, $clog2, 8'hFF or .field)."""
    return _NAME_RE.findall(text)


def replace_names(text: str, new: Mapping[str, str]) -> str:
    return _NAME_RE.sub(lambda m: new.get(m.group(0), m.group(0)), text)


# ---------------------------------------------------------------------------
# Sources ("from" side of a wire)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class PortRef:
    """A top-level input port."""

    port: str


@dataclass(frozen=True)
class PinRef:
    """An instance output pin."""

    inst: str
    port: str

    @property
    def key(self) -> str:
        return f"{self.inst}.{self.port}"


@dataclass(frozen=True)
class Const:
    text: str
    # None: width-agnostic ('0, '1) or unknown (enum value).
    width: int | None


@dataclass(frozen=True)
class Source:
    ref: PortRef | PinRef | Const
    invert: bool = False
    # Which part of the signal: ".r", "[7:0]", ".r[3:0]" ("": all of it).
    select: str = ""

    def __str__(self) -> str:
        r = self.ref
        if isinstance(r, Const):
            body = r.text
        elif isinstance(r, PinRef):
            body = r.key
        else:
            body = r.port
        return ("~" if self.invert else "") + body + self.select


_SIZED_RE = re.compile(r"(\d+)'[sS]?[bBoOdDhH][0-9a-fA-F_xXzZ?]+\Z")
_FILL_RE = re.compile(r"'[01xXzZ]\Z")
_ENUM_RE = re.compile(rf"{IDENT}::{IDENT}\Z")
_INDEX = r"[\w$+\-*/() ]+"
_SELECT = rf"(?:\.{IDENT}|\[{_INDEX}(?::{_INDEX})?\])"
_SELECT_RE = re.compile(rf"(?:{_SELECT}\s*)+\Z")
_REF_RE = re.compile(rf"(~?)({IDENT})((?:{_SELECT}\s*)*)\Z")
_FIELD_RE = re.compile(rf"\.({IDENT})")


def parse_select(text: str) -> str:
    """A part of a signal, as it is written on a wire. Raises ValueError."""
    t = text.strip()
    if not _SELECT_RE.match(t) or t.count("(") != t.count(")"):
        raise ValueError(f"'{t}' is not a part of a signal (bits [7:0], a bit [3], or a field .name)")
    return re.sub(r"\s+", "", t)


def split_select(text: str) -> tuple[str, str]:
    """("ctrl", "[5:0]") of "ctrl[5:0]"."""
    m = re.match(rf"({IDENT})\s*(.*)\Z", text.strip(), re.DOTALL)
    if m is None or not m.group(2):
        return text.strip(), ""
    return m.group(1), parse_select(m.group(2))


def parse_const(text: str) -> Const | None:
    t = text.strip()
    if m := _SIZED_RE.match(t):
        return Const(t, int(m.group(1)))
    if _FILL_RE.match(t) or _ENUM_RE.match(t):
        return Const(t, None)
    return None


def parse_source(text: str, ports: Container[str] = ()) -> Source:
    """Parse a source string. Raises ValueError with a readable message. ports: the names
    of the top-level ports ("a.b" is a field of the port a, or the pin b of a block a)."""
    t = str(text).strip()
    if (c := parse_const(t)) is not None:
        return Source(c)
    if t.startswith("~") and parse_const(t[1:]) is not None:
        raise ValueError(f"'{t}': write the inverted constant directly instead of '~'")
    if re.fullmatch(r"\d*'[sS]?[bBoOdDhH][0-9a-fA-F_xXzZ?]+|-?\d+", t):
        raise ValueError(f"'{t}': constants must be sized (e.g. 8'hFF), or '0 / '1")
    m = _REF_RE.match(t)
    if not m or t.count("(") != t.count(")"):
        raise ValueError(
            f"'{t}': expected <port>, <instance>.<port>, a part of one ([7:0], .field), "
            "~<source> or a sized constant"
        )
    inv, name, rest = m.group(1) == "~", m.group(2), re.sub(r"\s+", "", m.group(3))
    pin = _FIELD_RE.match(rest)
    if pin is None or name in ports:
        return Source(PortRef(name), inv, rest)
    return Source(PinRef(name, pin.group(1)), inv, rest[pin.end():])


def matches(name: str, patterns: Iterable[str]) -> bool:
    return any(fnmatch.fnmatchcase(name, p) for p in patterns)


def sink_of(inst: str | None, port: str) -> str:
    """Wire id: the sink. "<inst>.<port>" for instance inputs, "<port>" for top outputs."""
    return f"{inst}.{port}" if inst else port


# ---------------------------------------------------------------------------
# Layout file
# ---------------------------------------------------------------------------

Num = int | float


class XY(_Model):
    x: Num
    y: Num


class WireLayout(_Model):
    # Bend points of the wire, absolute coordinates.
    points: list[tuple[Num, Num]] = Field(default_factory=list[tuple[Num, Num]])


class LayoutRules(_Model):
    """How export draws and places things. Also editable on the draw.io title box."""

    # Top-level inputs drawn as a small label next to each pin instead of a wire
    # (glob patterns, e.g. [clk, rst_n]).
    net_labels: list[str] = Field(default_factory=list[str])
    # Order of ports in the side columns: "pin" (height of the pin they connect
    # to; fewer crossings) or "yaml" (order in the connection file).
    port_order: Literal["pin", "yaml"] = "pin"
    column_gap: int = Field(default=200, ge=40)
    row_gap: int = Field(default=80, ge=20)
    # Crossings of different nets drawn as a small arc, branches of a net as a dot.
    jumps: bool = True
    dots: bool = True
    # Router costs, in pixels of wire length.
    bend_cost: int = Field(default=40, ge=0)
    cross_cost: int = Field(default=120, ge=0)
    # The parts tray next to the diagram (to copy parts from): the modules of the file
    # list, also the generic parts ("all"; they are in draw.io's panel after
    # `grtl setup`), or no tray.
    parts: Literal["modules", "all", "none"] = "modules"
    # Signal colours: name pattern (glob) -> colour ("#e07000", "#e70", "orange").
    # A pattern matches a top-level port, or the driving pin "<inst>.<port>";
    # the first matching pattern wins. Coloured: wires, net labels, ports.
    colors: dict[str, str] = Field(default_factory=dict[str, str])

    @field_validator("parts", mode="before")
    @classmethod
    def _parts(cls, v: object) -> object:
        return {"true": "all", "false": "none"}.get(str(v).lower(), v)

    @field_validator("colors")
    @classmethod
    def _check_colors(cls, v: dict[str, str]) -> dict[str, str]:
        for pat, color in v.items():
            if not COLOR_RE.fullmatch(str(color)):
                raise ValueError(f"{pat}: '{color}' is not a colour (#rrggbb, #rgb or a name; "
                                 "quote it in YAML: '#e07000')")
        return v


COLOR_RE = re.compile(r"#[0-9a-fA-F]{3}(?:[0-9a-fA-F]{3})?|[a-zA-Z]+")

RULE_FIELDS: tuple[str, ...] = tuple(LayoutRules.model_fields)


class Layout(_Model):
    rules: LayoutRules = Field(default_factory=LayoutRules)
    title: XY | None = None
    nodes: dict[str, XY] = Field(default_factory=dict[str, XY])
    ports: dict[str, XY] = Field(default_factory=dict[str, XY])
    # Constant shapes, keyed by the sink they drive.
    consts: dict[str, XY] = Field(default_factory=dict[str, XY])
    # Net labels (a top-level input drawn next to a pin), keyed by the sink.
    labels: dict[str, XY] = Field(default_factory=dict[str, XY])
    # Keyed by sink.
    wires: dict[str, WireLayout] = Field(default_factory=dict[str, WireLayout])
    # Shapes that are not part of the circuit (text, frames ...): raw draw.io XML.
    decorations: list[str] = Field(default_factory=list[str])
    # Additional draw.io pages, kept verbatim.
    pages: list[str] = Field(default_factory=list[str])


def num(v: float) -> Num:
    """Coordinates: keep integers as integers so files stay tidy and stable."""
    r = round(float(v), 2)
    return int(r) if r == int(r) else r


# ---------------------------------------------------------------------------
# Plain data (for YAML output). Field order is chosen for readability.
# ---------------------------------------------------------------------------


def design_to_data(d: Design) -> dict[str, object]:
    out: dict[str, object] = {"top": d.top}
    if d.filelist:
        out["filelist"] = d.filelist
    if d.symbols:
        out["symbols"] = d.symbols
    if d.logic_modules:
        out["logic_modules"] = list(d.logic_modules)
    out["sv"] = d.sv.model_dump()
    if d.parameters:
        out["parameters"] = dict(d.parameters)
    ports: dict[str, object] = {}
    for name, p in d.ports.items():
        e: dict[str, object] = {"dir": p.dir}
        if p.type is not None:
            e["type"] = p.type
        if p.from_ is not None:
            e["from"] = p.from_
        ports[name] = e
    out["ports"] = ports
    nodes: dict[str, object] = {}
    for name, n in d.nodes.items():
        if isinstance(n, ConcatNode):
            nodes[name] = {"kind": n.kind, "inputs": list(n.inputs)}
            continue
        e = {"kind": n.kind, "module": n.module}
        if isinstance(n, StubNode):
            e["ports"] = dict(n.ports)
        if n.params:
            e["params"] = dict(n.params)
        if n.connect:
            e["connect"] = dict(n.connect)
        if n.unused:
            e["unused"] = list(n.unused)
        nodes[name] = e
    out["nodes"] = nodes
    return out


def layout_to_data(lay: Layout) -> dict[str, object]:
    out: dict[str, object] = {"rules": lay.rules.model_dump()}
    if lay.title is not None:
        out["title"] = {"x": num(lay.title.x), "y": num(lay.title.y)}
    for key, table in (("nodes", lay.nodes), ("ports", lay.ports), ("consts", lay.consts),
                       ("labels", lay.labels)):
        if table:
            out[key] = {k: {"x": num(v.x), "y": num(v.y)} for k, v in table.items()}
    wires = {
        k: {"points": [[num(x), num(y)] for x, y in w.points]}
        for k, w in lay.wires.items()
        if w.points
    }
    if wires:
        out["wires"] = wires
    if lay.decorations:
        out["decorations"] = list(lay.decorations)
    if lay.pages:
        out["pages"] = list(lay.pages)
    return out

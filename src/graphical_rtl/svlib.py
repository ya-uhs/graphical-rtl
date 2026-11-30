"""Reading the hand-written SV modules with pyslang.

Everything the tool knows about lower-level modules (port names, directions,
types with parameters applied) comes from elaborating them with slang, so the
type names are the original ones (e.g. ``vid_pkg::stats_t``).
"""

from __future__ import annotations

import re
import shlex
from dataclasses import dataclass, field, replace
from pathlib import Path
from collections.abc import Iterable
from typing import Any, Literal, cast

import pyslang
from pyslang import ast, parsing, syntax

from .gates import Symbol, builtin_files, builtin_symbol
from .schema import EXPR_RE, names_in, replace_names

Direction = Literal["input", "output", "inout"]

_DIRS: dict[ast.ArgumentDirection, Direction] = {
    ast.ArgumentDirection.In: "input",
    ast.ArgumentDirection.Out: "output",
    ast.ArgumentDirection.InOut: "inout",
}


class SvError(Exception):
    pass


@dataclass(frozen=True)
class PortInfo:
    name: str
    direction: Direction
    # Packed type as written in a declaration, e.g. "logic [23:0]", "vid_pkg::stats_t".
    type: str
    # Bits (bitstream width for unpacked arrays).
    width: int
    # Unpacked dimensions, e.g. "[0:3]" ("" for none).
    unpacked: str = ""
    is_enum: bool = False
    # Set for an SV interface port: `type` is then "<interface>.<modport>".
    iface: IfaceRef | None = None
    # The type as the module declares it, where that depends on its parameters ("logic [DW-1:0]").
    declared: str = field(default="", compare=False)
    # Where the type depends on top-level parameters: what it is for each of the values
    # that were tried (first: as they are), (type, bits). `type` is then written in terms
    # of the parameters.
    at: tuple[tuple[str, int], ...] = field(default=(), compare=False)

    def view(self, i: int) -> tuple[str, int]:
        """(type, bits) for the i-th values of the top-level parameters."""
        return self.at[i] if self.at else (self.full_type, self.width)

    @property
    def full_type(self) -> str:
        return f"{self.type} {self.unpacked}" if self.unpacked else self.type

    def decl(self, name: str) -> str:
        return f"{self.type} {name}{' ' + self.unpacked if self.unpacked else ''}"


@dataclass(frozen=True)
class IfaceRef:
    """The interface side of an interface port: which interface, which modport."""

    interface: str
    modport: str
    # (member, direction seen from the port) in modport order
    members: tuple[tuple[str, Direction], ...]

    @property
    def type(self) -> str:
        return f"{self.interface}.{self.modport}"


@dataclass
class InterfaceInfo:
    """An SV interface definition, elaborated with default parameter values."""

    name: str
    params: list[ParamInfo]
    # modport -> (member, direction, bits)
    modports: dict[str, list[tuple[str, Direction, int]]]

    def param(self, name: str) -> ParamInfo | None:
        return next((p for p in self.params if p.name == name), None)


@dataclass(frozen=True)
class ParamInfo:
    name: str
    is_type: bool
    default: str


@dataclass
class ModuleInfo:
    name: str
    params: list[ParamInfo]
    ports: list[PortInfo]
    # How it is drawn (None: a plain block).
    symbol: Symbol | None = None
    # The comment above the module.
    doc: tuple[str, ...] = ()

    def port(self, name: str) -> PortInfo | None:
        return next((p for p in self.ports if p.name == name), None)

    def param(self, name: str) -> ParamInfo | None:
        return next((p for p in self.params if p.name == name), None)

    @property
    def inputs(self) -> list[PortInfo]:
        return [p for p in self.ports if p.direction == "input"]

    @property
    def outputs(self) -> list[PortInfo]:
        return [p for p in self.ports if p.direction == "output"]


@dataclass
class Filelist:
    files: list[Path] = field(default_factory=list[Path])
    incdirs: list[Path] = field(default_factory=list[Path])
    defines: list[str] = field(default_factory=list[str])

    @classmethod
    def read(cls, path: Path) -> Filelist:
        """Read a simulator-style file list. Relative paths are relative to the list."""
        fl = cls()
        fl._read(path, set())
        return fl

    def _read(self, path: Path, seen: set[Path]) -> None:
        path = path.resolve()
        if path in seen:
            raise SvError(f"{path}: file list includes itself")
        seen.add(path)
        if not path.is_file():
            raise SvError(f"file list not found: {path}")
        base = path.parent
        text = re.sub(r"//.*|#.*", "", path.read_text())
        toks = shlex.split(text)
        i = 0
        while i < len(toks):
            tok = toks[i]
            if tok.startswith("+incdir+"):
                self.incdirs += [base / d for d in tok[len("+incdir+") :].split("+") if d]
            elif tok.startswith("+define+"):
                self.defines += [d for d in tok[len("+define+") :].split("+") if d]
            elif tok in ("-f", "-F") and i + 1 < len(toks):
                i += 1
                self._read(base / toks[i], seen)
            elif tok.startswith("-"):
                raise SvError(f"{path}: unsupported option '{tok}'")
            else:
                self.files.append(base / tok)
            i += 1


def _type_info(t: ast.Type) -> tuple[str, str, bool]:
    """(packed type text, unpacked dims, is_enum) for a port type, usable in the top."""
    while t.isAlias:
        name = str(t)
        if "::" in name:  # package type: keep the original name
            return name, "", t.canonicalType.isEnum
        # type parameter (m.T) or a module/$unit-local typedef: use what it stands for
        assert isinstance(t, ast.TypeAliasType)
        t = t.targetType.type
    if t.isEnum or t.isStruct or t.isPackedUnion or t.isUnpackedUnion:
        raise SvError(f"anonymous {t.kind.name} type '{t}' cannot be declared in the top")
    text = str(t)
    packed, _, unpacked = text.partition("$")
    packed = re.sub(r"(?<=\S)\[", " [", packed, count=1)
    return packed, unpacked.replace("$", ""), False


def _port_info(p: ast.PortSymbol | ast.InterfacePortSymbol,
               ifaces: dict[str, InterfaceInfo]) -> PortInfo:
    if isinstance(p, ast.InterfacePortSymbol):
        return _iface_port_info(p, ifaces)
    t = p.type
    tname, unpacked, is_enum = _type_info(t)
    width = t.bitstreamWidth if t.isUnpackedArray else t.bitWidth
    return PortInfo(p.name, _DIRS.get(p.direction, "inout"), tname, width, unpacked, is_enum,
                    declared=_declared(p, unpacked))


def _declared(p: ast.PortSymbol, unpacked: str) -> str:
    """The type as written, if it names one of the module's parameters."""
    var: Any = p.internalSymbol
    written = " ".join(str(getattr(getattr(var, "declaredType", None), "typeSyntax", None) or "").split())
    body: Any = p.parentScope
    names = {x.name for x in cast(Iterable[ast.Symbol], body)
             if isinstance(x, ast.ParameterSymbol | ast.TypeParameterSymbol)} if body is not None else set[str]()
    if not names & set(names_in(written)):
        return ""
    if written.startswith(("[", "signed", "unsigned")):
        written = f"logic {written}"
    return f"{written} {unpacked}" if unpacked else written


def _doc(inst: ast.InstanceSymbol) -> tuple[str, ...]:
    """The comment lines right above a module (a blank line ends them)."""
    syn: Any = inst.definition.syntax
    if syn is None:
        return ()
    out: list[str] = []
    newlines = 0
    for t in cast(Iterable[Any], syn.getFirstToken().trivia):
        kind = t.kind
        text = str(t.getRawText())
        if kind == parsing.TriviaKind.EndOfLine:
            newlines += 1
            if newlines > 1:
                out = []
        elif kind == parsing.TriviaKind.LineComment:
            out.append(text.strip().lstrip("/").rstrip())
            newlines = 0
        elif kind == parsing.TriviaKind.BlockComment:
            out += [x.strip().strip("*/").rstrip() for x in text.strip().splitlines()]
            newlines = 0
    return tuple(x.removeprefix(" ") for x in out if x.strip())


def _iface_port_is_array(p: ast.InterfacePortSymbol) -> bool:
    d: Any = p
    dims = getattr(d, "declaredRange", None)
    return dims is not None and len(list(cast(Iterable[object], dims))) > 0


def _iface_port_info(p: ast.InterfacePortSymbol, ifaces: dict[str, InterfaceInfo]) -> PortInfo:
    """An interface port drawn as one pin. Its side (input/output) is where most of
    its bits flow: a 'master' style modport (data out, ready in) is an output."""
    where = f"port '{p.name}'"
    if p.isGeneric or p.isInvalid:
        raise SvError(f"{where}: generic interface ports are not supported")
    if not p.modport:
        raise SvError(f"{where}: interface ports must name a modport (e.g. {p.interfaceDef.name}.slave)")
    info = ifaces.get(p.interfaceDef.name)
    if info is None or p.modport not in info.modports:
        raise SvError(f"{where}: unknown interface/modport {p.interfaceDef.name}.{p.modport}")
    if _iface_port_is_array(p):
        raise SvError(f"{where}: arrays of interface ports are not supported")
    members = info.modports[p.modport]
    out_bits = sum(b for _, d, b in members if d == "output")
    in_bits = sum(b for _, d, b in members if d == "input")
    if any(d == "inout" for _, d, _ in members):
        raise SvError(f"{where}: modport {p.modport} has inout members (not supported)")
    side: Direction = "output" if out_bits > in_bits else "input"
    ref = IfaceRef(info.name, p.modport, tuple((n, d) for n, d, _ in members))
    return PortInfo(p.name, side, ref.type, 0, "", False, ref)


@dataclass
class InstSpec:
    module: str
    # Parameter overrides as SV text.
    params: dict[str, str] = field(default_factory=dict[str, str])


@dataclass
class Elaboration:
    # Ports of each instance, in declaration order.
    ports: dict[str, list[PortInfo]] = field(default_factory=dict[str, list[PortInfo]])
    # Value parameters of each instance after elaboration (name -> SV value text).
    params: dict[str, dict[str, str]] = field(default_factory=dict[str, dict[str, str]])
    # Explicit types (key -> info), e.g. top-level port types.
    types: dict[str, PortInfo] = field(default_factory=dict[str, PortInfo])
    # (key or None, message)
    errors: list[tuple[str | None, str]] = field(default_factory=list[tuple[str | None, str]])
    # Types of ports in terms of what the parameters of the instance were set to.
    written: dict[str, dict[str, str]] = field(default_factory=dict[str, dict[str, str]])


PROBE = "__grtl_probe"


# -- typed views of pyslang collections (its stubs use an unresolved `span[T]`) --


def top_instances(comp: ast.Compilation) -> list[ast.InstanceSymbol]:
    root: Any = comp.getRoot()
    return list(cast(Iterable[ast.InstanceSymbol], root.topInstances))


def members(inst: ast.InstanceSymbol) -> list[ast.Symbol]:
    body: Any = inst.body
    return list(cast(Iterable[ast.Symbol], body))


def port_list(inst: ast.InstanceSymbol) -> list[ast.Symbol]:
    body: Any = inst.body
    return list(cast(Iterable[ast.Symbol], body.portList))


def parameters(inst: ast.InstanceSymbol) -> list[ast.Symbol]:
    body: Any = inst.body
    return list(cast(Iterable[ast.Symbol], body.parameters))


def port_connections(inst: ast.InstanceSymbol) -> list[ast.PortConnection]:
    i: Any = inst
    return list(cast(Iterable[ast.PortConnection], i.portConnections))


class SvLibrary:
    def __init__(self, filelist: Filelist, symbols: dict[str, Symbol] | None = None,
                 stubs: dict[str, str] | None = None):
        self.filelist = filelist
        self.symbols = symbols or {}
        self.sm = pyslang.SourceManager()
        pp = parsing.PreprocessorOptions()
        pp.additionalIncludePaths = [str(d) for d in filelist.incdirs]
        pp.predefines = list(filelist.defines)
        self._bag = pyslang.Bag([pp])
        self.trees: list[syntax.SyntaxTree] = []
        for f in filelist.files:
            if not f.is_file():
                raise SvError(f"source file not found: {f}")
            self.trees.append(syntax.SyntaxTree.fromFile(str(f), self.sm, self._bag))
        # Built-in parts (a module of the same name in the file list wins).
        own = {d.name for d in self._compile("", "").getDefinitions() if isinstance(d, ast.DefinitionSymbol)}
        self.builtin = {n: f for n, f in builtin_files().items() if n not in own}
        # Stubs (module -> SV text), and those that are in the file list by now.
        self.written = {n for n in stubs or {} if n in own or n in self.builtin}
        self.stubs = {n: t for n, t in (stubs or {}).items() if n not in self.written}
        for n, text in self.stubs.items():
            self.trees.append(syntax.SyntaxTree.fromText(text, self.sm, f"<stub {n}>", "", self._bag))
        for f in self.builtin.values():
            self.trees.append(syntax.SyntaxTree.fromFile(str(f), self.sm, self._bag))
        self._modules: dict[str, ModuleInfo] | None = None
        self._interfaces: dict[str, InterfaceInfo] = {}
        self._module_errors: dict[str, str] = {}

    @classmethod
    def from_filelist(cls, path: Path) -> SvLibrary:
        return cls(Filelist.read(path))

    @classmethod
    def load(cls, base: Path, filelist: str, symbols: dict[str, Symbol] | None = None,
             stubs: dict[str, str] | None = None) -> SvLibrary:
        """The modules of a design ("" for none but the built-in parts)."""
        return cls(Filelist.read(base / filelist) if filelist else Filelist(), symbols, stubs)

    def with_stubs(self, stubs: dict[str, str]) -> SvLibrary:
        return SvLibrary(self.filelist, self.symbols, stubs) if stubs else self

    # -- compilation helpers -------------------------------------------------

    def _compile(self, text: str, name: str) -> ast.Compilation:
        comp = ast.Compilation()
        for t in self.trees:
            comp.addSyntaxTree(t)
        if text:
            comp.addSyntaxTree(syntax.SyntaxTree.fromText(text, self.sm, name, "", self._bag))
        return comp

    def _diags(
        self, comp: ast.Compilation, only_file: str | None = None, probe: bool = False
    ) -> list[tuple[str, int, bool, str]]:
        """(file, line, is_error, message). In probes, interface ports are left
        unconnected on purpose, so that error is dropped."""
        eng = pyslang.DiagnosticEngine(self.sm)
        out: list[tuple[str, int, bool, str]] = []
        for d in comp.getAllDiagnostics():
            if probe and str(d.code) == "DiagCode(InterfacePortNotConnected)":
                continue
            fname = self.sm.getFileName(d.location)
            if only_file is not None and fname != only_file:
                continue
            line = self.sm.getLineNumber(d.location)
            out.append((fname, line, d.isError(), eng.formatMessage(d)))
        return out

    @staticmethod
    def _probe_instances(comp: ast.Compilation) -> dict[str, ast.InstanceSymbol]:
        out: dict[str, ast.InstanceSymbol] = {}
        for top in top_instances(comp):
            if top.name != PROBE:
                continue
            for m in members(top):
                if isinstance(m, ast.InstanceSymbol):
                    out[m.name] = m
        return out

    def library_errors(self) -> list[str]:
        comp = self._compile("", "")
        return [f"{f}:{ln}: {msg}" for f, ln, err, msg in self._diags(comp) if err]

    # -- module database -----------------------------------------------------

    @property
    def modules(self) -> dict[str, ModuleInfo]:
        """All modules in the library, elaborated with default parameter values."""
        if self._modules is None:
            comp = self._compile("", "")
            defs = [d for d in comp.getDefinitions() if isinstance(d, ast.DefinitionSymbol)]
            names = sorted(d.name for d in defs if d.definitionKind == ast.DefinitionKind.Module)
            inames = sorted(d.name for d in defs if d.definitionKind == ast.DefinitionKind.Interface)
            lines = [f"module {PROBE};"]
            line_of: dict[int, str] = {}
            for i, n in enumerate(names):
                lines.append(f"  {n} u{i} ();")
                line_of[len(lines)] = n
            for i, n in enumerate(inames):
                lines.append(f"  {n} i{i} ();")
                line_of[len(lines)] = n
            lines.append("endmodule")
            comp = self._compile("\n".join(lines) + "\n", "<grtl-modules>")
            for _f, ln, err, msg in self._diags(comp, "<grtl-modules>", probe=True):
                if err and ln in line_of:
                    self._module_errors.setdefault(line_of[ln], msg)
            insts = self._probe_instances(comp)
            for i, n in enumerate(inames):
                inst = insts.get(f"i{i}")
                if inst is not None and n not in self._module_errors:
                    self._interfaces[n] = _interface_info(inst)
            mods: dict[str, ModuleInfo] = {}
            for i, n in enumerate(names):
                inst = insts.get(f"u{i}")
                if inst is None or n in self._module_errors:
                    continue
                try:
                    m = ModuleInfo(n, _params(inst), [_port_info(p, self._interfaces) for p in _ports(inst)])
                    own = self.symbols.get(n)
                    symbol = (own.fit([p.name for p in m.inputs], [p.name for p in m.outputs]) if own is not None
                              else builtin_symbol(n, [p.name for p in m.ports]))
                    mods[n] = replace(m, symbol=symbol, doc=_doc(inst))
                except SvError as e:
                    self._module_errors[n] = str(e)
            self._modules = mods
        return self._modules

    @property
    def interfaces(self) -> dict[str, InterfaceInfo]:
        """All SV interfaces in the library, elaborated with default parameter values."""
        _ = self.modules
        return self._interfaces

    @property
    def module_errors(self) -> dict[str, str]:
        """Modules that cannot be used, and why."""
        _ = self.modules
        return self._module_errors

    def module_error(self, name: str) -> str | None:
        return self.module_errors.get(name)

    # -- elaboration of a design's instances ---------------------------------

    def elaborate(
        self,
        top_params: dict[str, int],
        instances: dict[str, InstSpec],
        types: dict[str, str] | None = None,
    ) -> Elaboration:
        """Elaborate instances with their parameters; also measure explicit types."""
        lines = [f"module {PROBE};"]
        line_of: dict[int, str] = {}
        for name, val in top_params.items():
            lines.append(f"  localparam int {name} = {val};")
            line_of[len(lines)] = f"param:{name}"
        for name, spec in instances.items():
            ov = ", ".join(f".{k}({v})" for k, v in spec.params.items())
            lines.append(f"  {spec.module} {'#(' + ov + ') ' if ov else ''}{name} ();")
            line_of[len(lines)] = f"node:{name}"
        type_vars: dict[str, str] = {}
        for i, (key, text) in enumerate((types or {}).items()):
            var = f"__grtl_t{i}"
            type_vars[key] = var
            lines.append(f"  {text} {var};")
            line_of[len(lines)] = key
        lines.append("endmodule")
        name = "<grtl-probe>"
        comp = self._compile("\n".join(lines) + "\n", name)
        res = Elaboration()
        ifaces = self.interfaces
        for f, ln, err, msg in self._diags(comp, probe=True):
            if not err:
                continue
            if f == name:
                res.errors.append((line_of.get(ln), msg))
            else:
                res.errors.append((None, f"{f}:{ln}: {msg}"))
        insts = self._probe_instances(comp)
        for name in instances:
            inst = insts.get(name)
            if inst is None:
                continue
            try:
                res.ports[name] = [_port_info(p, ifaces) for p in _ports(inst)]
            except SvError as e:
                res.errors.append((f"node:{name}", str(e)))
            res.params[name] = _param_values(inst)
            res.written[name] = _written(inst, instances[name].params, res.ports.get(name, []))
        if type_vars:
            for top in top_instances(comp):
                if top.name != PROBE:
                    continue
                vars_ = {m.name: m for m in members(top) if isinstance(m, ast.VariableSymbol)}
                for key, var in type_vars.items():
                    v = vars_.get(var)
                    if v is None:
                        continue
                    t = v.type
                    if t.isError:
                        continue
                    try:
                        tname, unpacked, is_enum = _type_info(t)
                    except SvError as e:
                        res.errors.append((key, str(e)))
                        continue
                    width = t.bitstreamWidth if t.isUnpackedArray else t.bitWidth
                    res.types[key] = PortInfo(var, "inout", tname, width, unpacked, is_enum)
        return res

    def measure(self, top_params: dict[str, int], signals: dict[str, PortInfo]) -> dict[str, PortInfo]:
        """What types written in terms of the top-level parameters are for these values."""
        e = self.elaborate(top_params, {}, {k: p.type for k, p in signals.items()})
        bad = {k for k, _ in e.errors}
        return {k: replace(t, unpacked=signals[k].unpacked) for k, t in e.types.items() if k not in bad}

    def select_types(self, top_params: dict[str, int], selects: dict[str, tuple[PortInfo, str]],
                     ) -> tuple[dict[str, PortInfo], dict[str, str]]:
        """What parts of signals are: key -> (signal, "[7:0]") to key -> type, and what is
        wrong with the others."""
        lines = [f"module {PROBE};"]
        lines += [f"  localparam int {k} = {v};" for k, v in top_params.items()]
        line_of: dict[int, str] = {}
        for i, (key, (sig, sel)) in enumerate(selects.items()):
            lines.append(f"  {sig.decl(f'__grtl_v{i}')};")
            lines.append(f"  var type(__grtl_v{i}{sel}) __grtl_s{i};")
            line_of[len(lines)] = key
        lines.append("endmodule")
        name = "<grtl-selects>"
        comp = self._compile("\n".join(lines) + "\n", name)
        errors: dict[str, str] = {}
        for _f, ln, _err, msg in self._diags(comp, name):
            if ln in line_of:  # also what is only a warning in SV (bits that are not there)
                errors.setdefault(line_of[ln], msg)
        types: dict[str, PortInfo] = {}
        vars_ = {m.name: m for top in top_instances(comp) if top.name == PROBE
                 for m in members(top) if isinstance(m, ast.VariableSymbol)}
        for i, (key, (_sig, sel)) in enumerate(selects.items()):
            var = vars_.get(f"__grtl_s{i}")
            if key in errors or var is None:
                errors.setdefault(key, "not a part of the signal")
                continue
            t = var.type
            try:
                tname, unpacked, is_enum = _type_info(t)
            except SvError as e:
                errors[key] = str(e)
                continue
            width = t.bitstreamWidth if t.isUnpackedArray else t.bitWidth
            if sel.endswith("]") and re.fullmatch(r"logic \[\d+:\d+\]", tname):
                tname = f"logic [{width - 1}:0]"  # not "logic [9:2]"
            types[key] = PortInfo(key, "inout", tname, width, unpacked, is_enum)
        return types, errors

    # -- checking generated code ---------------------------------------------

    def check_top(self, sv_text: str, filename: str, top: str) -> list[str]:
        """Compile the generated top with the library. Any diagnostic in it is a problem."""
        comp = self._compile(sv_text, filename)
        out: list[str] = []
        for f, ln, err, msg in self._diags(comp):
            if f == filename:
                out.append(f"{f}:{ln}: {'error' if err else 'warning'}: {msg}")
            elif err:
                out.append(f"{f}:{ln}: error: {msg}")
        if not any(t.name == top for t in top_instances(comp)):
            out.append(f"{filename}: module '{top}' is not a top-level module")
        return out


def _ports(inst: ast.InstanceSymbol) -> list[ast.PortSymbol | ast.InterfacePortSymbol]:
    out: list[ast.PortSymbol | ast.InterfacePortSymbol] = []
    for p in port_list(inst):
        if not isinstance(p, ast.PortSymbol | ast.InterfacePortSymbol):
            raise SvError(f"{inst.definition.name}: port '{p.name}' is not a plain port")
        out.append(p)
    return out


def _param_values(inst: ast.InstanceSymbol) -> dict[str, str]:
    """Value parameters of an elaborated instance (including localparams)."""
    out: dict[str, str] = {}
    for p in parameters(inst):
        if isinstance(p, ast.ParameterSymbol):
            out[p.name] = str(p.value)
    return out


def _written(inst: ast.InstanceSymbol, params: dict[str, str], ports: list[PortInfo]) -> dict[str, str]:
    """The types of the ports as they can be written where the instance is: parameters
    replaced by what they were set to, or by what they are calculated from."""
    texts: dict[str, str] = {}  # of the parameters that were not set: what they are calculated from
    for p in parameters(inst) + members(inst):
        if p.name in texts:
            continue
        if isinstance(p, ast.ParameterSymbol):
            dt: Any = p.declaredType
            texts[p.name] = str(dt.initializerSyntax or p.value).strip()
        elif isinstance(p, ast.TypeParameterSymbol):
            texts[p.name] = str(p.syntax or "").partition("=")[2].strip()

    done = {n: t if re.fullmatch(r"[\w:]+", t) or not EXPR_RE.fullmatch(t) else f"({t})" for n, t in params.items()}

    def expand(text: str) -> str:
        for n in names_in(text):
            if n not in done and n in texts:
                t = expand(texts[n])
                done[n] = t if re.fullmatch(r"\w+", t) or not EXPR_RE.fullmatch(t) else f"({t})"
        return replace_names(text, done)

    return {p.name: expand(p.declared.removesuffix(p.unpacked).strip()) for p in ports if p.declared}


def _interface_info(inst: ast.InstanceSymbol) -> InterfaceInfo:
    modports: dict[str, list[tuple[str, Direction, int]]] = {}
    for m in members(inst):
        if isinstance(m, ast.ModportSymbol):
            ports: list[tuple[str, Direction, int]] = []
            mp: Any = m
            for x in cast(Iterable[ast.Symbol], mp):
                if isinstance(x, ast.ModportPortSymbol):
                    t = x.type
                    ports.append((x.name, _DIRS.get(x.direction, "inout"), t.bitWidth))
            modports[m.name] = ports
    return InterfaceInfo(inst.definition.name, _params(inst), modports)


def _params(inst: ast.InstanceSymbol) -> list[ParamInfo]:
    out: list[ParamInfo] = []
    for p in parameters(inst):
        if isinstance(p, ast.ParameterSymbol):
            if not p.isLocalParam:
                out.append(ParamInfo(p.name, False, str(p.value)))
        elif isinstance(p, ast.TypeParameterSymbol):
            if not p.isLocalParam:
                out.append(ParamInfo(p.name, True, str(p.targetType.type)))
    return out

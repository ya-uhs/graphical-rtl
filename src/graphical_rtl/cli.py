"""Command line: grtl setup | new | open | modules | symbols | generate | import | export | diff | check |
library | skill."""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

from .check import DesignError
from .setup import print_setup, run_setup
from .skill import write_skill
from .sync import ERRORS, Paths, SyncError, add_symbols, force, new_design, prepare_open, run_check, run_diff, run_generate, show_modules, write_library


def _log(msg: str) -> None:
    print(msg, flush=True)


def _report(e: Exception) -> None:
    if isinstance(e, DesignError):
        for i in e.issues:
            print(f"error: {i.msg}", file=sys.stderr)
    else:
        for line in str(e).splitlines():
            print(f"error: {line}" if not line.startswith("  ") else line, file=sys.stderr)


def cmd_generate(a: argparse.Namespace) -> int:
    run_generate(Path(a.design), Path(a.out), _log, tidy=bool(a.tidy))
    return 0


def cmd_import(a: argparse.Namespace) -> int:
    force(Path(a.design), "import", _log)
    return 0


def cmd_export(a: argparse.Namespace) -> int:
    force(Path(a.design), "export", _log, relayout=bool(a.relayout))
    return 0


def cmd_diff(a: argparse.Namespace) -> int:
    run_diff(Path(a.design), Path(a.out), _log, rev=a.rev,
             base=Path(a.base) if a.base else None, png=bool(a.png))
    return 0


def cmd_check(a: argparse.Namespace) -> int:
    run_check(Path(a.design), Path(a.out), _log)
    return 0


def cmd_modules(a: argparse.Namespace) -> int:
    show_modules(Path(a.design), list(a.module), _log)
    return 0


def cmd_skill(a: argparse.Namespace) -> int:
    for line in write_skill(Path(a.to)):
        _log(line)
    return 0


def cmd_library(a: argparse.Namespace) -> int:
    write_library(Paths.for_design(Path(a.design)), _log)
    return 0


def open_diagram(drawio: Path) -> bool:
    """Open the diagram in draw.io, or in whatever the OS uses for .drawio files."""
    if sys.platform == "win32":
        os.startfile(drawio)
        return True
    if sys.platform == "darwin":
        tries = [["open", "-a", "draw.io", str(drawio)], ["open", str(drawio)]]
        return any(subprocess.run(c, capture_output=True, check=False).returncode == 0 for c in tries)
    for name in ("drawio", "xdg-open"):
        if shutil.which(name):
            subprocess.Popen([name, str(drawio)], stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True)
            return True
    return False


def _open(p: Paths) -> int:
    """Bring the diagram up to date with the YAML, open it, and return. What is drawn
    is converted by `grtl generate`, not here."""
    try:
        prepare_open(p, _log)
    except ERRORS as e:
        _report(e)
        if not p.drawio.exists():
            return 1  # otherwise open it all the same: that is where it gets fixed
    if not open_diagram(p.drawio):
        _log(f"could not start draw.io: open {p.drawio} yourself")
    else:
        _log(f"opened {p.drawio}")
    _log("parts: 'graphical-rtl' in draw.io's shape panel (see `grtl setup`), and your modules next to "
         "the diagram (Cmd/Ctrl + drag copies one)")
    _log(f"after saving in draw.io: grtl generate {p.yaml}")
    return 0


def cmd_new(a: argparse.Namespace) -> int:
    p = new_design(Path(a.design), Path(a.filelist) if a.filelist else None,
                   [str(x) for x in a.logic.split(",") if x], _log)
    if a.no_open:
        prepare_open(p, _log)
        return 0
    return _open(p)


def cmd_setup(a: argparse.Namespace) -> int:
    if a.print:
        print(print_setup())
    else:
        run_setup(_log, remove=bool(a.remove), profile=Path(a.profile) if a.profile else None)
    return 0


def cmd_symbols(a: argparse.Namespace) -> int:
    path = add_symbols(Paths.for_design(Path(a.design)), list(a.module), _log)
    if not a.no_open:
        _log(f"opened {path}" if open_diagram(path) else f"could not start draw.io: open {path} yourself")
        _log(f"after saving in draw.io: grtl open {a.design} (or grtl generate)")
    return 0


def cmd_open(a: argparse.Namespace) -> int:
    p = Paths.for_design(Path(a.design))
    if not p.yaml.exists() and not p.drawio.exists():
        raise SyncError(f"no such design: neither {p.yaml} nor {p.drawio} exists")
    return _open(p)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="grtl", description="graphical-rtl: draw.io <-> YAML -> SystemVerilog")
    sub = ap.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("setup", help="put the generic parts in draw.io's shape panel (once; close draw.io first)")
    s.add_argument("--remove", action="store_true", help="take them out again")
    s.add_argument("--print", action="store_true", help="only print what to paste into Extras > Configuration")
    s.add_argument("--profile", help="another draw.io profile directory (for testing)")
    s.set_defaults(fn=cmd_setup)

    n = sub.add_parser("new", help="start a design: an empty diagram and its shape library, then open it")
    n.add_argument("design", help="<top> (or <top>.yaml)")
    n.add_argument("--filelist", help="file list of the lower modules (default: the .f file there, if there is one)")
    n.add_argument("--logic", default="lg_*", help="modules drawn as logic nodes (default: lg_*)")
    n.add_argument("--no-open", action="store_true", help="only write the files")
    n.set_defaults(fn=cmd_new)

    m = sub.add_parser("modules", help="list the modules that can be used, with their parameters and ports")
    m.add_argument("design", help="<top>.yaml, or a file list (.f)")
    m.add_argument("module", nargs="*", help="only these modules")
    m.set_defaults(fn=cmd_modules)

    y = sub.add_parser("symbols", help="draw how the modules look: the project's own symbols")
    y.add_argument("design", help="<top>.yaml (or <top>.drawio)")
    y.add_argument("module", nargs="*", help="modules to add (default: all of the file list)")
    y.add_argument("--no-open", action="store_true", help="only write the files")
    y.set_defaults(fn=cmd_symbols)

    o = sub.add_parser("open", help="open the diagram in draw.io, up to date with the YAML "
                                    "(convert what you draw with generate)")
    o.add_argument("design", help="<top>.yaml (or <top>.drawio)")
    o.set_defaults(fn=cmd_open)

    g = sub.add_parser("generate", help="sync YAML/draw.io (whichever changed), then generate and check SV")
    g.add_argument("design", help="<top>.yaml (or <top>.drawio)")
    g.add_argument("-o", "--out", default="gen", help="output directory (default: gen)")
    g.add_argument("--tidy", action="store_true", help="also draw the diagram again (routes the wires anew)")
    g.set_defaults(fn=cmd_generate)

    i = sub.add_parser("import", help="draw.io -> YAML, overwriting the YAML side")
    i.add_argument("design")
    i.set_defaults(fn=cmd_import)

    e = sub.add_parser("export", help="YAML -> draw.io, overwriting the diagram")
    e.add_argument("design")
    e.add_argument("--relayout", action="store_true",
                   help="place everything again by the rules (keeps rules and decorations)")
    e.set_defaults(fn=cmd_export)

    df = sub.add_parser("diff", help="changes since a git revision, with a marked-up diagram")
    df.add_argument("design")
    df.add_argument("--rev", default="HEAD", help="git revision to compare with (default: HEAD)")
    df.add_argument("--base", help="compare with this YAML file instead of git")
    df.add_argument("-o", "--out", default="gen", help="where to write <top>.diff.drawio")
    df.add_argument("--png", action="store_true", help="also render <top>.diff.png (draw.io CLI)")
    df.set_defaults(fn=cmd_diff)

    c = sub.add_parser("check", help="for CI: YAML valid, diagram and library in step, SV compiles "
                                     "(writes only the generated SV)")
    c.add_argument("design")
    c.add_argument("-o", "--out", default="gen")
    c.set_defaults(fn=cmd_check)

    lb = sub.add_parser("library", help="write <top>.lib.xml, the draw.io shapes for the modules (also done by generate)")
    lb.add_argument("design")
    lb.set_defaults(fn=cmd_library)

    sk = sub.add_parser("skill", help="put a skill for AI assistants into this project (.claude/skills/grtl)")
    sk.add_argument("--to", default=".claude/skills", help="skills directory (default: .claude/skills)")
    sk.set_defaults(fn=cmd_skill)

    a = ap.parse_args(argv)
    try:
        return int(a.fn(a))
    except ERRORS as ex:
        _report(ex)
        return 1


if __name__ == "__main__":
    sys.exit(main())

"""Command line: grtl generate | import | export | diff | check | library | watch."""

from __future__ import annotations

import argparse
import subprocess
import sys
import time
from pathlib import Path

from .check import DesignError
from .sync import ERRORS, Paths, force, run_check, run_diff, run_generate, write_library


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
    run_generate(Path(a.design), Path(a.out), _log)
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


def cmd_library(a: argparse.Namespace) -> int:
    write_library(Paths.for_design(Path(a.design)), _log)
    return 0


def cmd_watch(a: argparse.Namespace) -> int:
    """Polling fallback for `make watch` when neither entr nor inotifywait exists."""
    p = Paths.for_design(Path(a.design))
    files = [p.yaml, p.layout, p.drawio]

    def stamp() -> tuple[float, ...]:
        return tuple(f.stat().st_mtime if f.exists() else 0.0 for f in files)

    last: tuple[float, ...] | None = None
    _log(f"watching {', '.join(f.name for f in files)} (Ctrl-C to stop)")
    try:
        while True:
            s = stamp()
            if s != last:
                time.sleep(0.3)  # let the editor finish writing
                s = stamp()
                try:
                    run_generate(p.yaml, Path(a.out), _log)
                    if a.then:
                        subprocess.run(a.then, shell=True, check=False)
                except ERRORS as e:
                    _report(e)
                last = stamp()  # include our own writes
                _log("-- waiting for changes --")
            time.sleep(0.5)
    except KeyboardInterrupt:
        return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="grtl", description="graphical-rtl: draw.io <-> YAML -> SystemVerilog")
    sub = ap.add_subparsers(dest="cmd", required=True)

    g = sub.add_parser("generate", help="sync YAML/draw.io (whichever changed), then generate and check SV")
    g.add_argument("design", help="<top>.yaml (or <top>.drawio)")
    g.add_argument("-o", "--out", default="gen", help="output directory (default: gen)")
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

    w = sub.add_parser("watch", help="regenerate whenever the YAML or the diagram changes")
    w.add_argument("design")
    w.add_argument("-o", "--out", default="gen")
    w.add_argument("--then", help="shell command to run after each generate (e.g. 'make lint')")
    w.set_defaults(fn=cmd_watch)

    a = ap.parse_args(argv)
    try:
        return int(a.fn(a))
    except ERRORS as ex:
        _report(ex)
        return 1


if __name__ == "__main__":
    sys.exit(main())

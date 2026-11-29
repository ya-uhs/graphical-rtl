"""Command line: grtl new | open | generate | import | export | diff | check | library | watch."""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from .check import DesignError
from .sync import ERRORS, Paths, SyncError, force, new_design, run_check, run_diff, run_generate, write_library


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


def _watch(p: Paths, out: Path, then: str | None = None, opening: bool = False) -> int:
    """Generate now and whenever a file changes. `opening`: also open the diagram
    once there is one (even if it has errors: that is where they get fixed)."""
    files = [p.yaml, p.layout, p.drawio]
    opened = False

    def stamp() -> tuple[float, ...]:
        return tuple(f.stat().st_mtime if f.exists() else 0.0 for f in files)

    def log(msg: str) -> None:
        _log(msg)
        if opened and msg.startswith("export:"):
            _log(f"reopen {p.drawio.name} in draw.io, or click its 'file changed' bar: "
                 "it was rebuilt from the YAML")

    last: tuple[float, ...] | None = None
    _log(f"watching {', '.join(f.name for f in files)} (Ctrl-C to stop)")
    try:
        while True:
            s = stamp()
            if s != last:
                time.sleep(0.3)  # let the editor finish writing
                s = stamp()
                try:
                    run_generate(p.yaml, out, log)
                    if then:
                        subprocess.run(then, shell=True, check=False)
                except ERRORS as e:
                    _report(e)
                last = stamp()  # include our own writes
                if opening and not opened and p.drawio.exists():
                    opened = True
                    if open_diagram(p.drawio):
                        _log(f"opened {p.drawio} (save it there: the YAML and the SV follow)")
                        _log(f"shapes to draw with: File > Open Library > {p.base / (p.stem + '.lib.xml')}")
                    else:
                        _log(f"could not start draw.io: open {p.drawio} yourself")
                _log("-- waiting for changes --")
            time.sleep(0.5)
    except KeyboardInterrupt:
        return 0


def cmd_watch(a: argparse.Namespace) -> int:
    """Also the polling fallback for `make watch` without entr and inotifywait."""
    return _watch(Paths.for_design(Path(a.design)), Path(a.out), then=a.then)


def cmd_new(a: argparse.Namespace) -> int:
    p = new_design(Path(a.design), Path(a.filelist) if a.filelist else None,
                   [str(x) for x in a.logic.split(",") if x], _log)
    if a.no_open:
        run_generate(p.yaml, Path(a.out), _log)
        return 0
    return _watch(p, Path(a.out), opening=True)


def cmd_open(a: argparse.Namespace) -> int:
    p = Paths.for_design(Path(a.design))
    if not p.yaml.exists() and not p.drawio.exists():
        raise SyncError(f"no such design: neither {p.yaml} nor {p.drawio} exists")
    return _watch(p, Path(a.out), opening=True)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="grtl", description="graphical-rtl: draw.io <-> YAML -> SystemVerilog")
    sub = ap.add_subparsers(dest="cmd", required=True)

    n = sub.add_parser("new", help="start a design: an empty diagram and its shape library, then open it")
    n.add_argument("design", help="<top> (or <top>.yaml)")
    n.add_argument("--filelist", help="file list of the lower modules (default: the only .f file there)")
    n.add_argument("--logic", default="lg_*", help="modules drawn as logic nodes (default: lg_*)")
    n.add_argument("--no-open", action="store_true", help="only write the files")
    n.add_argument("-o", "--out", default="gen", help="output directory (default: gen)")
    n.set_defaults(fn=cmd_new)

    o = sub.add_parser("open", help="open the diagram in draw.io and keep the YAML and the SV "
                                    "in step with it (Ctrl-C to stop)")
    o.add_argument("design", help="<top>.yaml (or <top>.drawio)")
    o.add_argument("-o", "--out", default="gen", help="output directory (default: gen)")
    o.set_defaults(fn=cmd_open)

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

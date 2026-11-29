"""Review support: what changed, and the marked-up diagram."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

from graphical_rtl.check import Resolved, resolve
from graphical_rtl.diff import ADD, CHANGE, annotate, diff_designs
from graphical_rtl.export import export_drawio
from graphical_rtl.schema import Design, Layout
from graphical_rtl.svlib import SvLibrary
from graphical_rtl.sync import Paths, run_diff, sync


def _edited(design: Design) -> Design:
    """What an AI edit might look like: a new node in front of u_sel_and, an
    inverted select, a changed parameter."""
    d = design.model_copy(deep=True)
    d.parameters["H_ACTIVE"] = 32
    d.nodes = {
        "u_and_en": type(d.nodes["u_sel_and"]).model_validate(
            {"kind": "logic", "module": "lg_and2", "params": {"W": 1},
             "connect": {"a": "cfg_use_tpg", "b": "1'b1"}}),
        **d.nodes,
    }
    d.nodes["u_sel_and"].connect["a"] = "u_and_en.y"
    d.nodes["u_mux"].connect["sel"] = "~u_sel_reg.q"
    return d


def test_diff_designs(design: Design) -> None:
    changes = [str(c) for c in diff_designs(design, _edited(design))]
    assert changes == [
        "~ parameter H_ACTIVE: 16 -> 32",
        "+ node u_and_en: logic lg_and2 #(W=1)",
        "~ wire u_sel_and.a: cfg_use_tpg -> u_and_en.y",
        "~ wire u_mux.sel: u_sel_reg.q -> ~u_sel_reg.q",
    ]
    back = [str(c) for c in diff_designs(_edited(design), design)]
    assert "- node u_and_en (was logic lg_and2 #(W=1))" in back
    assert diff_designs(design, design) == []


def test_annotated_diagram(resolved: Resolved, lib: SvLibrary) -> None:
    new = _edited(resolved.design)
    changes = diff_designs(resolved.design, new)
    text, _ = export_drawio(resolve(new, lib), Layout())
    marked = annotate(text, resolved.design, new, changes, "review", (0, -200))

    def style(cid: str) -> str:
        chunk = marked.split(f'id="{cid}"')[1]
        return chunk.split('style="')[1].split('"')[0]

    assert f"strokeColor={ADD};" in style("node:u_and_en") and "strokeWidth=3" in style("node:u_and_en")
    assert f"strokeColor={CHANGE};" in style("wire:u_mux.sel")
    assert f"strokeColor={ADD};" in style("wire:u_and_en.a")  # wires of a new block are new
    assert f"strokeColor={CHANGE};" in style("grtl:design")  # a parameter changed
    assert 'id="diff:removed:u_mux.sel"' in marked  # the old wire, dashed
    assert 'id="diff:removed:u_sel_and.a"' in marked
    assert 'id="diff:legend"' in marked


def _git(cwd: Path, *args: str) -> None:
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com"}
    subprocess.run(["git", *args], cwd=cwd, env=env, check=True, capture_output=True)


def test_run_diff_against_git(workdir: Path) -> None:
    p = Paths.for_design(workdir / "vpipe_top.yaml")
    sync(p, lambda _m: None)
    _git(workdir, "init", "-q")
    _git(workdir, "add", "-A")
    _git(workdir, "commit", "-q", "-m", "base")
    p.yaml.write_text(p.yaml.read_text().replace("sel: u_sel_reg.q", "sel: ~u_sel_reg.q"))
    log: list[str] = []
    changes = run_diff(p.yaml, workdir / "gen", log.append, rev="HEAD")
    assert [str(c) for c in changes] == ["~ wire u_mux.sel: u_sel_reg.q -> ~u_sel_reg.q"]
    assert (workdir / "gen" / "vpipe_top.diff.drawio").exists()

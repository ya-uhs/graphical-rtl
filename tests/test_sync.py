"""`make generate`: convert from whichever side changed; stop if both did."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from graphical_rtl.cli import main
from graphical_rtl.sync import Paths, SyncError, do_export, run_check, run_generate, sync


def _quiet(_m: str) -> None:
    pass


def _move_block(drawio: Path, inst: str, dx: int) -> None:
    text = drawio.read_text()
    m = re.search(rf'id="node:{inst}"[^>]*>\s*<mxCell [^>]*>\s*<mxGeometry x="(\d+)"', text)
    assert m
    x = int(m.group(1))
    drawio.write_text(text[: m.start(1)] + str(x + dx) + text[m.end(1):])


def test_first_run_exports_then_nothing(workdir: Path, tmp_path: Path) -> None:
    p = Paths.for_design(workdir / "vpipe_top.yaml")
    assert sync(p, _quiet) == "export"
    assert p.drawio.exists() and p.layout.exists() and p.state.exists()
    assert sync(p, _quiet) == "none"
    out = run_generate(p.yaml, tmp_path / "gen", _quiet)
    assert out.read_text().startswith("// vpipe_top: generated")


def test_drawio_edit_is_imported(workdir: Path) -> None:
    p = Paths.for_design(workdir / "vpipe_top.yaml")
    sync(p, _quiet)
    yaml_before = p.yaml.read_text()
    _move_block(p.drawio, "u_mux", 40)
    assert sync(p, _quiet) == "import"
    assert p.yaml.read_text() == yaml_before  # only the layout changed
    assert re.search(r"u_mux: \{x: \d+", p.layout.read_text())
    assert sync(p, _quiet) == "none"


def test_drawio_rewire_keeps_yaml_comments(workdir: Path) -> None:
    p = Paths.for_design(workdir / "vpipe_top.yaml")
    sync(p, _quiet)
    text = p.drawio.read_text()
    text = re.sub(r'(id="wire:u_mux\.sel" style="[^"]*)"', r'\1endArrow=oval;endFill=0;"', text)
    p.drawio.write_text(text)
    assert sync(p, _quiet) == "import"
    y = p.yaml.read_text()
    assert "sel: ~u_sel_reg.q" in y or "sel: '~u_sel_reg.q'" in y
    assert "# --- input select ---" in y and "# external video in" in y


def test_yaml_edit_is_exported(workdir: Path) -> None:
    p = Paths.for_design(workdir / "vpipe_top.yaml")
    sync(p, _quiet)
    p.yaml.write_text(p.yaml.read_text().replace("d: u_sel_and.y", "d: ~u_sel_and.y"))
    assert sync(p, _quiet) == "export"
    assert "endArrow=oval" in p.drawio.read_text()


def test_both_changed_is_an_error(workdir: Path) -> None:
    p = Paths.for_design(workdir / "vpipe_top.yaml")
    sync(p, _quiet)
    p.yaml.write_text(p.yaml.read_text().replace("d: u_sel_and.y", "d: ~u_sel_and.y"))
    _move_block(p.drawio, "u_mux", 40)
    yaml_text, drawio_text = p.yaml.read_text(), p.drawio.read_text()
    with pytest.raises(SyncError, match="both changed"):
        sync(p, _quiet)
    assert (p.yaml.read_text(), p.drawio.read_text()) == (yaml_text, drawio_text)
    # The user picks a side.
    assert main(["import", str(p.drawio)]) == 0
    assert sync(p, _quiet) == "none"
    assert "~u_sel_and.y" not in p.yaml.read_text()


def test_both_changed_but_equivalent(workdir: Path) -> None:
    p = Paths.for_design(workdir / "vpipe_top.yaml")
    sync(p, _quiet)
    p.state.unlink()  # e.g. a fresh clone: no record of the last sync
    p.yaml.write_text(p.yaml.read_text() + "# a new comment\n")
    assert sync(p, _quiet) == "none"


def test_new_node_in_yaml_is_auto_placed(workdir: Path) -> None:
    p = Paths.for_design(workdir / "vpipe_top.yaml")
    sync(p, _quiet)
    p.yaml.write_text(p.yaml.read_text().replace(
        "      m_axis_tready: m_axis_tready\n",
        "      m_axis_tready: m_axis_tready\n"
        "  u_inv:\n    kind: logic\n    module: lg_and2\n    params: {W: 1}\n"
        "    connect: {a: cfg_use_tpg, b: \"1'b1\"}\n    unused: [y]\n",
    ))
    assert sync(p, _quiet) == "export"
    lay = p.layout.read_text()
    assert "u_inv: {x:" in lay and "u_inv.b: {x:" in lay
    assert 'id="const:u_inv.b"' in p.drawio.read_text()
    assert sync(p, _quiet) == "none"


def test_drawio_only_start(workdir: Path) -> None:
    """Starting from a diagram: the YAML files are created from it."""
    p = Paths.for_design(workdir / "vpipe_top.yaml")
    sync(p, _quiet)
    p.yaml.unlink()
    p.layout.unlink()
    p.state.unlink()
    assert sync(p, _quiet) == "import"
    assert p.yaml.exists() and "u_stats:" in p.yaml.read_text()


def test_cli_reports_errors(workdir: Path, capsys: pytest.CaptureFixture[str]) -> None:
    p = Paths.for_design(workdir / "vpipe_top.yaml")
    p.yaml.write_text(p.yaml.read_text().replace("module: axis_reg", "module: axis_regx"))
    assert main(["generate", str(p.yaml), "-o", str(workdir / "gen")]) == 1
    err = capsys.readouterr().err
    assert "u_oreg: module 'axis_regx' is not in the file list" in err


def test_stale_diagram_is_refused(workdir: Path) -> None:
    """A diagram left open in draw.io must not undo a newer YAML change."""
    p = Paths.for_design(workdir / "vpipe_top.yaml")
    sync(p, _quiet)
    open_in_drawio = p.drawio.read_text()  # what draw.io still has open
    # The YAML is changed (e.g. by AI) and the diagram is rebuilt.
    p.yaml.write_text(p.yaml.read_text().replace("d: u_sel_and.y", "d: ~u_sel_and.y"))
    assert sync(p, _quiet) == "export"
    # The person moves a block in the old copy and saves it over the new diagram.
    p.drawio.write_text(open_in_drawio)
    _move_block(p.drawio, "u_mux", 40)
    yaml_text = p.yaml.read_text()
    with pytest.raises(SyncError, match="older copy") as ei:
        sync(p, _quiet)
    assert "~ wire u_sel_reg.d: u_sel_and.y -> ~u_sel_and.y" in str(ei.value)
    assert p.yaml.read_text() == yaml_text  # nothing written
    # Normal edits of the current diagram keep working.
    do_export(p, _quiet)
    p.state.unlink()
    sync(p, _quiet)
    _move_block(p.drawio, "u_mux", 40)
    assert sync(p, _quiet) == "import"
    _move_block(p.drawio, "u_mux", 40)
    assert sync(p, _quiet) == "import"


def test_check_for_ci(workdir: Path) -> None:
    p = Paths.for_design(workdir / "vpipe_top.yaml")
    run_generate(p.yaml, workdir / "gen", _quiet)
    run_check(p.yaml, workdir / "gen", _quiet)  # all in step
    before = {f: f.read_text() for f in (p.yaml, p.layout, p.drawio)}
    # The YAML was edited but `make generate` was not run.
    p.yaml.write_text(p.yaml.read_text().replace("sel: u_sel_reg.q", "sel: ~u_sel_reg.q"))
    (workdir / "vpipe_top.lib.xml").unlink()
    with pytest.raises(SyncError) as ei:
        run_check(p.yaml, workdir / "gen", _quiet)
    msg = str(ei.value)
    assert "not in step" in msg and "lib.xml is out of date" in msg
    assert p.layout.read_text() == before[p.layout] and p.drawio.read_text() == before[p.drawio]


def test_library_compared_by_content() -> None:
    """zlib builds differ (macOS vs Linux): the same shapes may deflate differently."""
    import base64
    import zlib

    from graphical_rtl.drawio import compress
    from graphical_rtl.library import same_library

    xml = "<mxGraphModel><root><mxCell id='0'/></root></mxGraphModel>"
    raw = base64.b64decode(compress(xml))
    other = zlib.compressobj(0, zlib.DEFLATED, -15)  # stored: bytes always differ
    q = zlib.decompress(raw, -15)
    alt = base64.b64encode(other.compress(q) + other.flush()).decode("ascii")
    a = '<mxlibrary>[{"xml": "%s", "w": 1}]</mxlibrary>\n' % compress(xml)
    b = '<mxlibrary>[{"xml": "%s", "w": 1}]</mxlibrary>\n' % alt
    assert a != b and same_library(a, b)
    assert not same_library(a, a.replace('"w": 1', '"w": 2'))

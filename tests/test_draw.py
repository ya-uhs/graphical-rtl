"""Starting a design and drawing it: grtl new, names typed on shapes, renames,
warnings about lines that are not wires, and errors without their consequences."""

from __future__ import annotations

import shutil
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from graphical_rtl.cli import main
from graphical_rtl.drawio import plain, read_cells, read_pages, page_model
from graphical_rtl.sync import Paths, SyncError, do_import, run_check, run_generate

from .conftest import VPIPE


def _quiet(_m: str) -> None:
    pass


@pytest.fixture()
def parts(tmp_path: Path) -> Path:
    """Two lower modules and their file list; no design yet."""
    for f in ("lg_and2.sv", "lg_reg.sv"):
        shutil.copy(VPIPE / "rtl" / "logic" / f, tmp_path / f)
    (tmp_path / "my.f").write_text("lg_and2.sv\nlg_reg.sv\n")
    return tmp_path


def _new(d: Path, *args: str) -> int:
    return main(["new", str(d / "my_top"), "--no-open", *args])


def test_new(parts: Path) -> None:
    assert _new(parts) == 0
    p = Paths.for_design(parts / "my_top.yaml")
    assert p.yaml.exists() and p.drawio.exists() and (parts / "my_top.lib.xml").exists()
    assert not (parts / "gen").exists()  # generating is explicit
    run_check(p.yaml, parts / "gen", _quiet)


def test_new_does_not_overwrite(parts: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (parts / "my_top.yaml").write_text("top: my_top\n")
    assert _new(parts) == 1
    assert "already exists" in capsys.readouterr().err
    assert (parts / "my_top.yaml").read_text() == "top: my_top\n"


def test_new_does_not_guess_the_file_list(parts: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (parts / "other.f").write_text("lg_and2.sv\n")
    assert _new(parts) == 1
    assert "--filelist (found my.f, other.f)" in capsys.readouterr().err
    assert not (parts / "my_top.yaml").exists()
    assert _new(parts, "--filelist", str(parts / "other.f")) == 0
    assert "filelist: other.f" in (parts / "my_top.yaml").read_text()


def test_new_checks_first(parts: Path) -> None:
    assert main(["new", str(parts / "lg_reg"), "--no-open"]) == 1  # a module of the library
    assert _new(parts, "--filelist", str(parts / "nothing.f")) == 1
    assert not list(parts.glob("*.yaml"))


def test_missing_yaml_is_a_plain_error(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["library", str(tmp_path / "x.yaml")]) == 1
    assert "cannot read" in capsys.readouterr().err


def test_diff_without_git(workdir: Path, monkeypatch: pytest.MonkeyPatch,
                          capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setenv("PATH", "")
    assert main(["diff", str(workdir / "vpipe_top.yaml")]) == 1
    assert "git is not installed" in capsys.readouterr().err


# -- editing the diagram ----------------------------------------------------------


@pytest.fixture()
def p(workdir: Path) -> Paths:
    paths = Paths.for_design(workdir / "vpipe_top.yaml")
    run_generate(paths.yaml, workdir / "gen", _quiet)
    return paths


def _edit(p: Paths, old: str, new: str) -> None:
    text = p.drawio.read_text()
    assert old in text
    p.drawio.write_text(text.replace(old, new))


def _add(p: Paths, *cells: str) -> None:
    _edit(p, "</root>", "".join(cells) + "</root>")


def _ports(p: Paths) -> list[str]:
    sv = (p.base / "gen" / "vpipe_top.sv").read_text()
    head = sv[sv.index(") ("):sv.index(");")]
    return [line.split()[-1].rstrip(",") for line in head.splitlines()[1:] if line.strip()]


def test_names_can_be_typed_on_the_shape(p: Paths) -> None:
    """draw.io edits the attribute named by `placeholder`, unless editable=0."""
    p.layout.write_text("rules:\n  net_labels: [clk]\n")
    run_generate(p.yaml, p.base / "gen", _quiet)
    cells = {c.id: c for c in read_cells(page_model(read_pages(p.drawio.read_text())[0]))}
    for cid, attr in (("port:cfg_offset", "name"), ("label:u_tpg.clk", "name")):
        assert cells[cid].elem.get("placeholder") == attr
        assert "editable" not in cells[cid].style
    for cid in ("node:u_tpg", "pin:u_tpg.clk"):
        assert cells[cid].elem.get("placeholder") is None
        assert cells[cid].style["editable"] == "0"
    lib = (p.base / "vpipe_top.lib.xml").read_text()
    from graphical_rtl.library import _shapes  # pyright: ignore[reportPrivateUsage]
    found = {str(s["title"]): ET.fromstring(str(s["xml"])) for s in _shapes(lib)}
    for title, attr in (("input port", "name"), ("output port", "name"), ("constant", "value"),
                        ("net label (name of a top-level port)", "name")):
        o = found[title].find("root/object")
        assert o is not None and o.get("placeholder") == attr


def test_html_from_the_label_editor_is_dropped() -> None:
    assert plain("clk<br>") == "clk"
    assert plain("<span style='x'>8&#39;hFF</span>&nbsp;") == "8'hFF"


def test_rename_keeps_place_and_comments(p: Paths) -> None:
    before, text = _ports(p), p.yaml.read_text()
    _edit(p, 'name="cfg_offset"', 'name="cfg_bias&lt;br&gt;"')  # as typed on the shape
    _edit(p, 'instance="u_bright"', 'instance="u_gain"')
    run_generate(p.yaml, p.base / "gen", _quiet)
    assert _ports(p) == ["cfg_bias" if x == "cfg_offset" else x for x in before]
    assert p.yaml.read_text() == (text.replace("cfg_offset", "cfg_bias").replace("u_bright", "u_gain"))
    # again, while the diagram is still open: the cell id is the one of the first name
    _edit(p, 'name="cfg_bias&lt;br&gt;"', 'name="cfg_gain"')
    run_generate(p.yaml, p.base / "gen", _quiet)
    assert _ports(p) == ["cfg_gain" if x == "cfg_offset" else x for x in before]


def test_swapping_two_names(p: Paths) -> None:
    before = _ports(p)
    _edit(p, 'name="cfg_tpg_en"', 'name="TMP"')
    _edit(p, 'name="cfg_use_tpg"', 'name="cfg_tpg_en"')
    _edit(p, 'name="TMP"', 'name="cfg_use_tpg"')
    run_generate(p.yaml, p.base / "gen", _quiet)
    swap = {"cfg_tpg_en": "cfg_use_tpg", "cfg_use_tpg": "cfg_tpg_en"}
    assert _ports(p) == [swap.get(x, x) for x in before]


SHAPES = ('<mxCell id="s1" value="" style="shape=mxgraph.electrical.logic_gates.logic_gate;operation=and;" '
          'vertex="1" parent="1"><mxGeometry x="0" y="2000" width="100" height="80" as="geometry"/></mxCell>'
          '<mxCell id="s2" value="Note" style="rounded=0;" vertex="1" parent="1">'
          '<mxGeometry x="300" y="2000" width="100" height="80" as="geometry"/></mxCell>')


def _line(ends: str) -> str:
    return f'<mxCell id="l1" style="" edge="1" parent="1" {ends}><mxGeometry relative="1" as="geometry"/></mxCell>'


@pytest.mark.parametrize("ends,expect", [
    ('source="s1" target="s2"', "(and, 'Note')"),
    ('source="s2" target="s1"', "use grtl_and of 'graphical-rtl' in the shape panel"),
    ('source="s1"', "(and)"),
    ("", "not attached to anything"),
])
def test_lines_that_are_not_wires_are_reported(p: Paths, ends: str, expect: str) -> None:
    sv = (p.base / "gen" / "vpipe_top.sv").read_text()
    _add(p, SHAPES, _line(ends))
    log: list[str] = []
    run_generate(p.yaml, p.base / "gen", log.append)
    warnings = [m for m in log if m.startswith("warning:")]
    assert len(warnings) == 1 and expect in warnings[0] and "l1" in warnings[0]
    assert (p.base / "gen" / "vpipe_top.sv").read_text() == sv
    log.clear()
    run_check(p.yaml, p.base / "gen", log.append)  # kept, and reported again
    assert any(m.startswith("warning:") for m in log)


def test_shapes_alone_are_not_reported(p: Paths) -> None:
    _add(p, SHAPES)
    log: list[str] = []
    run_generate(p.yaml, p.base / "gen", log.append)
    assert not [m for m in log if m.startswith("warning:")]


def test_duplicate_port_is_one_error(p: Paths) -> None:
    _edit(p, 'name="cfg_pattern"', 'name="cfg_offset"')
    with pytest.raises(SyncError) as ei:
        do_import(p, _quiet)
    lines = str(ei.value).splitlines()[1:]
    assert len(lines) == 1 and "port 'cfg_offset' appears twice" in lines[0]


def test_duplicate_instance_has_no_pin_errors(p: Paths) -> None:
    _edit(p, 'instance="u_oreg"', 'instance="u_bright"')
    with pytest.raises(SyncError) as ei:
        do_import(p, _quiet)
    msg = str(ei.value)
    assert "instance name 'u_bright' is used by two shapes" in msg
    assert "pin is not inside a block" not in msg and "without grtl attributes" not in msg
    assert "is not connected" not in msg

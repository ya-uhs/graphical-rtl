"""The lower modules change under a design: the diagram's pins follow, and the rest of
the diagram does not."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from graphical_rtl.cli import main
from graphical_rtl.drawio import compress, page_model, read_cells, read_pages
from graphical_rtl.sync import Paths, SyncError, run_generate, sync
from graphical_rtl.check import DesignError, did_you_mean


def _quiet(_m: str) -> None:
    pass


@pytest.fixture()
def p(workdir: Path) -> Paths:
    paths = Paths.for_design(workdir / "vpipe_top.yaml")
    run_generate(paths.yaml, workdir / "gen", _quiet)
    return paths


def _module(p: Paths, name: str) -> Path:
    return next(p.base.glob(f"rtl/**/{name}.sv"))


def _change(p: Paths, module: str, old: str, new: str) -> None:
    f = _module(p, module)
    assert old in f.read_text()
    f.write_text(f.read_text().replace(old, new, 1))


def _add_input(p: Paths, name: str = "extra") -> None:
    f = _module(p, "axis_reg")
    f.write_text(re.sub(r"(input\s+logic\s+rst_n,)", rf"\1\n  input  logic {name},", f.read_text(), count=1))


def _generate(p: Paths) -> list[str]:
    log: list[str] = []
    run_generate(p.yaml, p.base / "gen", log.append)
    return log


def _pins(p: Paths, inst: str, kind: str = "pin") -> dict[str, tuple[float, float]]:
    cells = read_cells(page_model(read_pages(p.drawio.read_text())[0]))
    block = next(c for c in cells if c.attrs.get("instance") == inst)
    return {c.attrs["port"]: (c.box.x, c.box.y) for c in cells
            if c.parent == block.id and c.grtl == kind and c.box is not None}


def _wire(p: Paths, source: str, target: str, cid: str = "new") -> None:
    cell = (f'<mxCell id="{cid}" edge="1" parent="1" style="" source="{source}" target="{target}">'
            '<mxGeometry relative="1" as="geometry"/></mxCell>')
    p.drawio.write_text(p.drawio.read_text().replace("</root>", cell + "</root>"))


def _delete_wire(p: Paths, cid: str) -> None:
    text, n = re.subn(rf'<mxCell id="{re.escape(cid)}".*?</mxCell>', "", p.drawio.read_text(), flags=re.S)
    assert n == 1
    p.drawio.write_text(text)


def _cell_of_pin(p: Paths, inst: str, port: str) -> str:
    cells = read_cells(page_model(read_pages(p.drawio.read_text())[0]))
    block = next(c for c in cells if c.attrs.get("instance") == inst)
    return next(c.id for c in cells if c.parent == block.id and c.attrs.get("port") == port)


def test_new_input_can_be_wired_in_the_diagram(p: Paths) -> None:
    _add_input(p)
    before, old = _pins(p, "u_bright"), _pins(p, "u_oreg")
    with pytest.raises(DesignError, match="u_oreg.extra: input is not connected"):
        _generate(p)
    pins = _pins(p, "u_oreg")  # what was there has not moved: its wires are routed to it
    assert {k: v for k, v in pins.items() if k != "extra"} == old
    assert pins["extra"][1] not in {y for x, y in old.values() if x == pins["extra"][0]}
    assert _pins(p, "u_bright") == before
    # A second try does not change the file again.
    text = p.drawio.read_text()
    with pytest.raises(DesignError):
        _generate(p)
    assert p.drawio.read_text() == text
    # Wired in draw.io, it goes through.
    _wire(p, "port:cfg_tpg_en", _cell_of_pin(p, "u_oreg", "extra"))
    _generate(p)
    assert "extra: cfg_tpg_en" in p.yaml.read_text()
    assert main(["export", str(p.yaml)]) == 0  # now in the order of the module
    pins = _pins(p, "u_oreg")
    assert pins["rst_n"][1] < pins["extra"][1] < pins["s_axis_tdata"][1]
    assert re.search(r"\.extra +\(cfg_tpg_en\)", (p.base / "gen" / "vpipe_top.sv").read_text())


def test_new_input_can_be_wired_in_the_yaml(p: Paths) -> None:
    _add_input(p)
    with pytest.raises(DesignError):
        _generate(p)
    y = p.yaml.read_text()
    at = y.index("  u_oreg:")
    p.yaml.write_text(y[:at] + y[at:].replace("rst_n: rst_n\n", "rst_n: rst_n\n      extra: cfg_tpg_en\n", 1))
    assert "export: vpipe_top.yaml -> vpipe_top.drawio" in _generate(p)


def test_open_adds_the_pin_too(p: Paths, monkeypatch: pytest.MonkeyPatch) -> None:
    def fake(_d: Path) -> bool:
        return True

    monkeypatch.setattr("graphical_rtl.cli.open_diagram", fake)
    _add_input(p)
    assert main(["open", str(p.yaml)]) == 0
    assert "extra" in _pins(p, "u_oreg")


def test_edits_that_are_not_converted_survive(p: Paths) -> None:
    _add_input(p)
    p.drawio.write_text(re.sub(r'(id="wire:u_mux\.sel" style="[^"]*)"', r'\1endArrow=oval;"',
                               p.drawio.read_text()))
    with pytest.raises(SyncError, match="u_oreg.extra: input is not connected"):
        _generate(p)
    _wire(p, "port:cfg_tpg_en", _cell_of_pin(p, "u_oreg", "extra"))
    _generate(p)
    assert "~u_sel_reg.q" in p.yaml.read_text() and "extra: cfg_tpg_en" in p.yaml.read_text()


def test_removed_port_keeps_its_wire_until_it_is_dealt_with(p: Paths) -> None:
    f = _module(p, "axis_stats")
    f.write_text(f.read_text().replace("rst_n", "reset_n"))
    with pytest.raises(DesignError) as ei:
        _generate(p)
    assert "'axis_stats' has no port 'rst_n' (did you mean reset_n?)" in str(ei.value)
    assert "rst_n" in _pins(p, "u_stats", "stale") and "reset_n" in _pins(p, "u_stats")
    text = p.drawio.read_text()
    p.drawio.write_text(text + " ")  # saved, but the wire was left alone
    with pytest.raises(SyncError) as ei2:
        _generate(p)
    assert "u_stats.rst_n: the module has no such port any more: delete the wire" in str(ei2.value)
    old = _cell_of_pin(p, "u_stats", "rst_n")
    new = _cell_of_pin(p, "u_stats", "reset_n")
    p.drawio.write_text(p.drawio.read_text().replace(f'target="{old}"', f'target="{new}"'))
    _generate(p)
    assert "reset_n: rst_n" in p.yaml.read_text()
    assert not _pins(p, "u_stats", "stale")


def test_removed_port_whose_wire_is_deleted(p: Paths) -> None:
    original = _module(p, "axis_reg").read_text()
    _add_input(p)
    with pytest.raises(DesignError):
        _generate(p)
    _wire(p, "port:cfg_tpg_en", _cell_of_pin(p, "u_oreg", "extra"))
    _generate(p)
    _module(p, "axis_reg").write_text(original)
    with pytest.raises(DesignError, match="'axis_reg' has no port 'extra'"):
        _generate(p)
    _delete_wire(p, "new")
    _generate(p)
    assert "extra" not in p.yaml.read_text()
    assert "extra" not in _pins(p, "u_oreg") and not _pins(p, "u_oreg", "stale")


def test_restored_port(p: Paths) -> None:
    original = _module(p, "axis_stats").read_text()
    before = _pins(p, "u_stats")
    _module(p, "axis_stats").write_text(original.replace("rst_n", "reset_n"))
    with pytest.raises(DesignError):
        _generate(p)
    _module(p, "axis_stats").write_text(original)
    _generate(p)
    assert _pins(p, "u_stats") == before and not _pins(p, "u_stats", "stale")


def test_port_that_turned_around(p: Paths) -> None:
    _change(p, "lg_and2", "input  logic [W-1:0] b", "output logic [W-1:0] b")
    with pytest.raises((DesignError, SyncError)):
        _generate(p)
    assert "b" in _pins(p, "u_sel_and", "stale") and "b" in _pins(p, "u_sel_and")


def test_unused_output_that_is_gone(p: Paths) -> None:
    """Nothing to decide: both sides just follow."""
    f = _module(p, "lg_and2")
    original = f.read_text()
    f.write_text(original.replace("output logic [W-1:0] y", "output logic [W-1:0] dbg,\n  output logic [W-1:0] y"))
    with pytest.raises(DesignError, match="dbg: output is not connected"):
        _generate(p)
    y = p.yaml.read_text()
    p.yaml.write_text(y.replace("      b: cfg_tpg_en\n", "      b: cfg_tpg_en\n    unused: [dbg]\n"))
    _generate(p)
    f.write_text(original)
    _generate(p)
    assert "dbg" not in p.yaml.read_text() and "dbg" not in _pins(p, "u_sel_and")


def test_nothing_changed_nothing_touched(p: Paths) -> None:
    text = p.drawio.read_text()
    f = _module(p, "axis_reg")
    f.write_text(f.read_text() + "\n// a comment\n")
    assert not [m for m in _generate(p) if m.startswith("update:")]
    assert p.drawio.read_text() == text


def test_compressed_diagram(p: Paths) -> None:
    text = p.drawio.read_text()
    m = re.search(r"<mxGraphModel.*</mxGraphModel>", text, re.S)
    assert m
    p.drawio.write_text(text.replace(m.group(0), compress(m.group(0))))
    _generate(p)
    _add_input(p)
    with pytest.raises(DesignError):
        _generate(p)
    assert "extra" in _pins(p, "u_oreg")


def test_stray_newlines_in_names(p: Paths) -> None:
    """Return in draw.io's Edit Data adds a line break, which breaks the label."""
    text = p.drawio.read_text()
    at = text.index('instance="u_sel_and" module="lg_and2"')
    p.drawio.write_text(text[:at] + text[at:].replace(
        'instance="u_sel_and" module="lg_and2"',
        'instance="u_my_and&#10;" module="lg_and2&#10;&#10;"', 1))
    log = _generate(p)
    assert any("removed stray line breaks from 2 names" in m for m in log)
    assert 'instance="u_my_and"' in p.drawio.read_text() and 'module="lg_and2"' in p.drawio.read_text()
    assert "u_my_and:" in p.yaml.read_text()
    assert sync(p, _quiet) == "none"


@pytest.mark.parametrize("name,expect", [
    ("u_sel_and", " (did you mean lg_and2?)"),
    ("axis_regs", " (did you mean axis_reg or axis_stats?)"),
    ("zzz", " (modules: axis_reg, axis_stats, lg_and2)"),
])
def test_did_you_mean(name: str, expect: str) -> None:
    assert did_you_mean(name, ["lg_and2", "axis_reg", "axis_stats"], "modules") == expect


def test_unknown_module_suggests(p: Paths) -> None:
    p.yaml.write_text(p.yaml.read_text().replace("module: lg_and2", "module: u_sel_and"))
    with pytest.raises(DesignError, match=r"'u_sel_and' is not in the file list \(did you mean lg_and2 or grtl_and\?\)"):
        _generate(p)

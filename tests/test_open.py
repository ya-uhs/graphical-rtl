"""`grtl open`: open the diagram, up to date with the YAML, and return. Converting what
was drawn is left to `grtl generate`."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from graphical_rtl import cli
from graphical_rtl.sync import Paths, SyncError, sync


@pytest.fixture()
def p(workdir: Path) -> Paths:
    return Paths.for_design(workdir / "vpipe_top.yaml")


@pytest.fixture(autouse=True)
def opened(monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    calls: list[Path] = []

    def fake(drawio: Path) -> bool:
        calls.append(drawio)
        return True

    monkeypatch.setattr(cli, "open_diagram", fake)
    return calls


def _open(p: Paths) -> int:
    return cli.main(["open", str(p.yaml)])


def _quiet(_m: str) -> None:
    pass


def _invert_sel(p: Paths) -> None:
    text = p.drawio.read_text()
    p.drawio.write_text(re.sub(r'(id="wire:u_mux\.sel" style="[^"]*)"', r'\1endArrow=oval;"', text))


def _edit_yaml(p: Paths) -> None:
    p.yaml.write_text(p.yaml.read_text().replace("H_ACTIVE: 16", "H_ACTIVE: 32"))


def test_unconverted_drawing_is_left_alone(p: Paths, opened: list[Path],
                                           capsys: pytest.CaptureFixture[str]) -> None:
    sync(p, _quiet)
    _invert_sel(p)
    before = (p.yaml.read_text(), p.drawio.read_text())
    assert _open(p) == 0
    assert (p.yaml.read_text(), p.drawio.read_text()) == before and opened == [p.drawio]
    assert "has edits that are not converted yet" in capsys.readouterr().out
    assert sync(p, _quiet) == "import"  # generate still converts it
    assert "~u_sel_reg.q" in p.yaml.read_text()
    (p.base / "vpipe.f").unlink()  # nothing has changed, but this must be said
    assert _open(p) == 0
    assert "file list not found" in capsys.readouterr().err


def test_both_changed_is_left_alone(p: Paths, opened: list[Path], capsys: pytest.CaptureFixture[str]) -> None:
    sync(p, _quiet)
    _invert_sel(p)
    _edit_yaml(p)
    before = (p.yaml.read_text(), p.drawio.read_text())
    assert _open(p) == 0
    assert (p.yaml.read_text(), p.drawio.read_text()) == before and opened == [p.drawio]
    assert "and vpipe_top.yaml changed too" in capsys.readouterr().out
    with pytest.raises(SyncError) as ei:  # says who changed what
        sync(p, _quiet)
    assert ("  changed in vpipe_top.yaml:\n    ~ parameter H_ACTIVE: 16 -> 32\n"
            "  changed in vpipe_top.drawio:\n    ~ wire u_mux.sel: u_sel_reg.q -> ~u_sel_reg.q\n") in str(ei.value)


@pytest.mark.parametrize("direction", ["export", "import"])
def test_the_overwritten_side_is_kept(p: Paths, direction: str, capsys: pytest.CaptureFixture[str]) -> None:
    sync(p, _quiet)
    _invert_sel(p)
    _edit_yaml(p)
    lost = p.drawio if direction == "export" else p.yaml
    before = lost.read_text()
    assert cli.main([direction, str(p.yaml)]) == 0
    assert lost.with_name(lost.name + ".bak").read_text() == before
    assert f"kept as {lost.name}.bak" in capsys.readouterr().out
    assert sync(p, _quiet) == "none"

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


def test_makes_the_diagram_but_no_sv(p: Paths, opened: list[Path], capsys: pytest.CaptureFixture[str]) -> None:
    assert _open(p) == 0
    assert opened == [p.drawio] and p.drawio.exists()
    assert (p.base / "vpipe_top.lib.xml").exists()
    assert not (p.base / "gen").exists()
    assert f"grtl generate {p.yaml}" in capsys.readouterr().out


def test_yaml_edits_reach_the_diagram(p: Paths, opened: list[Path]) -> None:
    sync(p, _quiet)
    _edit_yaml(p)
    assert _open(p) == 0
    assert 'param_H_ACTIVE="32"' in p.drawio.read_text() and opened == [p.drawio]
    assert sync(p, _quiet) == "none"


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


def test_fresh_clone(p: Paths, capsys: pytest.CaptureFixture[str]) -> None:
    """No record of a sync, but both sides agree: nothing to say."""
    sync(p, _quiet)
    p.state.unlink()
    drawio = p.drawio.read_text()
    assert _open(p) == 0
    assert "note:" not in capsys.readouterr().out
    assert p.drawio.read_text() == drawio and p.state.exists()


def test_diagram_with_errors_is_opened(p: Paths, opened: list[Path], capsys: pytest.CaptureFixture[str]) -> None:
    sync(p, _quiet)
    p.state.unlink()
    p.drawio.write_text(p.drawio.read_text().replace('target="pin:u_bright.offset"', ""))
    assert _open(p) == 0
    assert "cannot import" in capsys.readouterr().err and opened == [p.drawio]


def test_bad_yaml(p: Paths, opened: list[Path], capsys: pytest.CaptureFixture[str]) -> None:
    good = p.yaml.read_text()
    p.yaml.write_text(good.replace("module: axis_reg", "module: axis_regx"))
    assert _open(p) == 1 and opened == []  # there is nothing to open yet
    p.yaml.write_text(good)
    sync(p, _quiet)
    p.yaml.write_text(good.replace("module: axis_reg", "module: axis_regx"))
    assert _open(p) == 0 and opened == [p.drawio]
    assert "axis_regx" in capsys.readouterr().err


def test_without_drawio_or_design(p: Paths, monkeypatch: pytest.MonkeyPatch,
                                  capsys: pytest.CaptureFixture[str]) -> None:
    def cannot(_d: Path) -> bool:
        return False

    monkeypatch.setattr(cli, "open_diagram", cannot)
    assert _open(p) == 0
    assert "could not start draw.io" in capsys.readouterr().out
    assert cli.main(["open", str(p.base / "nothing.yaml")]) == 1
    assert "no such design" in capsys.readouterr().err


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


def test_nothing_to_keep(p: Paths) -> None:
    sync(p, _quiet)
    _edit_yaml(p)
    assert cli.main(["export", str(p.yaml)]) == 0  # the diagram had nothing new
    assert cli.main(["export", "--relayout", str(p.yaml)]) == 0
    assert not list(p.base.glob("*.bak"))


def test_watch_is_gone(p: Paths) -> None:
    with pytest.raises(SystemExit):
        cli.main(["watch", str(p.yaml)])

"""`grtl open`: open the diagram and keep everything in step while it is edited."""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path

import pytest

from graphical_rtl import cli
from graphical_rtl.sync import Paths


def _run(monkeypatch: pytest.MonkeyPatch, workdir: Path, steps: list[Callable[[], None]],
         can_open: bool = True) -> list[Path]:
    """Run `grtl open`; at each idle moment do the next step, then press Ctrl-C."""
    opened: list[Path] = []
    todo = list(steps)

    def fake_open(drawio: Path) -> bool:
        opened.append(drawio)
        return can_open

    def fake_sleep(sec: float) -> None:
        if sec != 0.5:  # not the idle wait
            return
        if not todo:
            raise KeyboardInterrupt
        todo.pop(0)()

    monkeypatch.setattr(cli, "open_diagram", fake_open)
    monkeypatch.setattr(time, "sleep", fake_sleep)
    assert cli.main(["open", str(workdir / "vpipe_top.yaml"), "-o", str(workdir / "gen")]) == 0
    return opened


def test_open_makes_the_diagram_and_the_sv(
        workdir: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    p = Paths.for_design(workdir / "vpipe_top.yaml")
    assert not p.drawio.exists()
    assert _run(monkeypatch, workdir, []) == [p.drawio]
    assert p.drawio.exists() and (workdir / "gen" / "vpipe_top.sv").exists()
    assert "reopen" not in capsys.readouterr().out  # it was built before it was opened


def test_open_follows_yaml_edits(
        workdir: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    p = Paths.for_design(workdir / "vpipe_top.yaml")

    def edit() -> None:
        p.yaml.write_text(p.yaml.read_text().replace("sel: u_sel_reg.q", "sel: ~u_sel_reg.q"))

    assert _run(monkeypatch, workdir, [edit]) == [p.drawio]  # opened once
    assert "(~u_sel_reg__q)" in (workdir / "gen" / "vpipe_top.sv").read_text()
    assert "reopen vpipe_top.drawio" in capsys.readouterr().out


def test_open_a_diagram_with_errors(
        workdir: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """It has to be opened to be fixed."""
    p = Paths.for_design(workdir / "vpipe_top.yaml")
    _run(monkeypatch, workdir, [])
    p.drawio.write_text(p.drawio.read_text().replace('target="pin:u_bright.offset"', ""))
    before = p.yaml.read_text()
    assert _run(monkeypatch, workdir, []) == [p.drawio]
    assert "cannot import" in capsys.readouterr().err
    assert p.yaml.read_text() == before


def test_open_without_drawio_or_design(
        workdir: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    _run(monkeypatch, workdir, [], can_open=False)
    assert "could not start draw.io" in capsys.readouterr().out
    assert cli.main(["open", str(workdir / "nothing.yaml")]) == 1
    assert "no such design" in capsys.readouterr().err

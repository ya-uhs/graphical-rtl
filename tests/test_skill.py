"""grtl skill: the skill for AI assistants says what is true of this version."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from graphical_rtl.cli import main
from graphical_rtl.skill import SKILL_DIR, skill_text
from graphical_rtl.yamlio import load_design_text

from .skill_reference import REFERENCE, build

SKILL = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")


def test_the_reference_is_what_the_manual_says() -> None:
    assert REFERENCE.read_text(encoding="utf-8") == build(), "run: uv run python tests/skill_reference.py"


def test_the_example_works(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (text,) = re.findall(r"```yaml\n(.*?)```", SKILL, re.DOTALL)
    top = load_design_text(text, "example").top
    (tmp_path / f"{top}.yaml").write_text(text)
    assert main(["generate", str(tmp_path / f"{top}.yaml"), "-o", str(tmp_path / "gen")]) == 0
    assert "warning" not in capsys.readouterr().out
    sv = (tmp_path / "gen" / f"{top}.sv").read_text()
    assert ".b (~stop)" in sv and "grtl_dff_arn u_ff" in sv


def test_the_commands_exist(capsys: pytest.CaptureFixture[str]) -> None:
    used = set(re.findall(r"`grtl (\w+)", SKILL))
    assert {"generate", "modules", "diff", "new"} <= used
    for cmd in used:
        with pytest.raises(SystemExit) as e:
            main([cmd, "--help"])
        assert e.value.code == 0
    options = capsys.readouterr().out
    assert all(o in options for o in re.findall(r" (--[a-z-]+)", SKILL))


@pytest.mark.parametrize("how", ["inside", "after", "all"])
def test_what_somebody_wrote_into_it_is_kept(tmp_path: Path, how: str, capsys: pytest.CaptureFixture[str]) -> None:
    to = tmp_path / "skills"
    assert main(["skill", "--to", str(to)]) == 0
    path = to / "grtl" / "SKILL.md"
    text = path.read_text(encoding="utf-8")
    mine = {"inside": text.replace("## 手順", "## うちの手順"), "after": text + "うちの決まり\n", "all": "mine\n"}[how]
    path.write_text(mine, encoding="utf-8")
    capsys.readouterr()
    assert main(["skill", "--to", str(to)]) == 0
    assert path.read_text(encoding="utf-8") == skill_text("SKILL.md")
    assert (to / "grtl" / "SKILL.md.bak").read_text(encoding="utf-8") == mine
    assert "SKILL.md was edited: kept as SKILL.md.bak" in capsys.readouterr().out

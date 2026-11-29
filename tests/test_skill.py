"""grtl skill: the skill for AI assistants says what is true of this version."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from graphical_rtl.cli import main
from graphical_rtl.skill import FILES, SKILL_DIR, skill_text
from graphical_rtl.yamlio import load, load_design_text

from .skill_reference import REFERENCE, build

SKILL = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
SRC = Path(__file__).resolve().parents[1] / "src" / "graphical_rtl"


def test_the_reference_is_what_the_manual_says() -> None:
    assert REFERENCE.read_text(encoding="utf-8") == build(), "run: uv run python tests/skill_reference.py"


def test_front_matter_is_of_the_open_format(tmp_path: Path) -> None:
    m = re.match(r"---\n(.*?\n)---\n", SKILL, re.S)
    assert m
    (tmp_path / "meta.yaml").write_text(m.group(1), encoding="utf-8")
    meta = load(tmp_path / "meta.yaml")
    assert set(meta) <= {"name", "description", "license", "compatibility", "metadata", "allowed-tools"}
    assert meta["name"] == "grtl" and 0 < len(meta["description"]) <= 1024 and len(meta["compatibility"]) <= 500


def test_the_example_works(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (text,) = re.findall(r"```yaml\n(.*?)```", SKILL, re.S)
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


def test_the_messages_are_the_ones_that_are_printed() -> None:
    code = "\n".join(p.read_text(encoding="utf-8") for p in SRC.glob("*.py"))
    table = SKILL.partition("## エラーの読み方")[2]
    quoted = re.findall(r"`([^`]+)`", "\n".join(row.split("|")[1] for row in table.splitlines() if row.startswith("| `")))
    quoted += ["both changed since the last sync", "did you mean"]
    assert len(quoted) >= 9
    for message in quoted:
        for part in re.split(r"'x'|: a -> b.*", message):
            assert part.strip(" '") in code, message


def test_links_lead_somewhere() -> None:
    for name in FILES:
        for target in re.findall(r"\]\(([^)#]+)", (SKILL_DIR / name).read_text(encoding="utf-8")):
            assert (SKILL_DIR / target).is_file(), f"{name}: {target}"


def _skill(tmp_path: Path) -> Path:
    return tmp_path / ".claude" / "skills" / "grtl"


def test_written_into_the_project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                  capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.chdir(tmp_path)
    assert main(["skill"]) == 0
    assert {p.name for p in _skill(tmp_path).iterdir()} == set(FILES)
    assert (_skill(tmp_path) / "SKILL.md").read_text(encoding="utf-8").startswith(SKILL)
    capsys.readouterr()
    assert main(["skill"]) == 0
    assert capsys.readouterr().out.count("(unchanged)") == len(FILES)


def test_another_place(tmp_path: Path) -> None:
    assert main(["skill", "--to", str(tmp_path / ".agents" / "skills")]) == 0
    assert (tmp_path / ".agents" / "skills" / "grtl" / "reference.md").is_file()


def test_an_older_one_is_replaced(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    to = tmp_path / ".claude" / "skills"
    old = tmp_path / "old"
    old.mkdir()
    for name in FILES:
        (old / name).write_text("what the last version said\n", encoding="utf-8")
    with monkeypatch.context() as m:
        m.setattr("graphical_rtl.skill.SKILL_DIR", old)
        assert main(["skill", "--to", str(to)]) == 0
    assert main(["skill", "--to", str(to)]) == 0
    assert (to / "grtl" / "SKILL.md").read_text(encoding="utf-8") == skill_text("SKILL.md")
    assert {p.name for p in (to / "grtl").iterdir()} == set(FILES)  # nobody had edited it: no .bak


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

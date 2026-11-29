"""`grtl skill`: teach an AI to write designs. Puts a skill (https://agentskills.io) into a
project; it comes with the tool, so it always describes the version that is installed."""

from __future__ import annotations

import hashlib
import re
from importlib.metadata import version
from pathlib import Path

SKILL_DIR = Path(__file__).parent / "skills" / "grtl"
NAME = "grtl"
FILES = ("SKILL.md", "reference.md")

_MARK = re.compile(r"\n<!-- graphical-rtl (\S+) ([0-9a-f]{12}) -->\n\Z")


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:12]


def skill_text(name: str) -> str:
    """A file of the skill as it is written: it ends in a mark that tells later whether
    somebody edited it."""
    body = (SKILL_DIR / name).read_text(encoding="utf-8")
    return f"{body}\n<!-- graphical-rtl {version('graphical-rtl')} {_hash(body)} -->\n"


def edited(text: str) -> bool:
    """Whether a file that was written before is no longer as it was written."""
    m = _MARK.search(text)
    return m is None or _hash(text[:m.start()]) != m.group(2)


def write_skill(to: Path) -> list[str]:
    """Write the skill under `to` (".claude/skills"). What somebody edited is kept as .bak."""
    out: list[str] = []
    d = to / NAME
    d.mkdir(parents=True, exist_ok=True)
    for name in FILES:
        path, text = d / name, skill_text(name)
        old = path.read_text(encoding="utf-8") if path.exists() else None
        if old == text:
            out.append(f"skill: {path} (unchanged)")
            continue
        if old is not None and edited(old):
            bak = path.with_name(path.name + ".bak")
            bak.write_text(old, encoding="utf-8")
            out.append(f"skill: {path} was edited: kept as {bak.name}")
        path.write_text(text, encoding="utf-8")
        out.append(f"skill: {path}")
    return out

"""The skill's reference.md is made of these sections of docs/usage.md.

    uv run python tests/skill_reference.py     # after editing them
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REFERENCE = ROOT / "src" / "graphical_rtl" / "skills" / "grtl" / "reference.md"
SECTIONS = ("## 接続ファイル `<top>.yaml`", "## SV interface ポート", "### 汎用部品", "### stub（まだ書いていないモジュール）")
HEADER = "# `<top>.yaml` の書式\n\n"


def section(text: str, heading: str) -> str:
    """From a heading up to the next one of its level or above."""
    start = text.index(f"\n{heading}\n") + 1
    level = len(heading) - len(heading.lstrip("#"))
    m = re.compile(rf"^#{{1,{level}}} ", re.MULTILINE).search(text, start + len(heading))
    return text[start:m.start() if m else len(text)].rstrip() + "\n"


def build() -> str:
    usage = (ROOT / "docs" / "usage.md").read_text(encoding="utf-8")
    return HEADER + "\n".join(re.sub(r"\A#+", "##", section(usage, h)) for h in SECTIONS)


if __name__ == "__main__":
    REFERENCE.write_text(build(), encoding="utf-8")
    print(REFERENCE)

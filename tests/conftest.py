from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from graphical_rtl.check import Resolved, resolve
from graphical_rtl.schema import Design, Layout
from graphical_rtl.svlib import SvLibrary
from graphical_rtl.yamlio import load_design, load_layout

ROOT = Path(__file__).resolve().parents[1]
VPIPE = ROOT / "examples" / "vpipe"
VPIPE_YAML = VPIPE / "vpipe_top.yaml"


@pytest.fixture(scope="session")
def lib() -> SvLibrary:
    return SvLibrary.from_filelist(VPIPE / "vpipe.f")


@pytest.fixture()
def design() -> Design:
    return load_design(VPIPE_YAML)


@pytest.fixture()
def layout() -> Layout:
    return load_layout(VPIPE / "vpipe_top.layout.yaml")


@pytest.fixture()
def resolved(design: Design, lib: SvLibrary) -> Resolved:
    return resolve(design, lib)


@pytest.fixture()
def workdir(tmp_path: Path) -> Path:
    """A copy of the vpipe example (RTL, file list, YAML; no diagram yet)."""
    dst = tmp_path / "vpipe"
    shutil.copytree(VPIPE, dst, ignore=shutil.ignore_patterns("build", "*.drawio", "*.layout.yaml", ".*.sync.json"))
    return dst

from __future__ import annotations

from collections.abc import Callable, Generator
from contextlib import AbstractContextManager, contextmanager
from pathlib import Path

import pytest

from graphical_rtl.setup import drawio_window, find_drawio, run_setup

from .app import App

Open = Callable[[Path], AbstractContextManager[App]]


@pytest.fixture(scope="session")
def drawio(tmp_path_factory: pytest.TempPathFactory) -> Open:
    """Opens a diagram in a draw.io with a profile of its own (never the user's),
    which has been through `grtl setup`."""
    exe, tmp = find_drawio(), tmp_path_factory.mktemp("drawio")
    assert exe is not None, "draw.io is not installed"
    run_setup(print, profile=tmp / "profile", backups=tmp)

    @contextmanager
    def window(file: Path) -> Generator[App]:
        with drawio_window(exe, tmp / "profile", file) as page:
            app = App(page)
            try:
                yield app
            except BaseException:
                app.shot(file.with_suffix(".failed.png"))
                raise

    return window

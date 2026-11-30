"""Entry point for the PyInstaller build (same as the `grtl` console script)."""

import sys

from graphical_rtl.cli import main

if __name__ == "__main__":
    sys.exit(main())

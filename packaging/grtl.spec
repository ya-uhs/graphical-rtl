# PyInstaller spec: one-file `grtl` executable.
#   uv run --with pyinstaller pyinstaller packaging/grtl.spec
# The package's data files (parts/*.sv, skills/, ...) are collected from the installed
# package, so new data directories are picked up without editing this file.
# draw.io and git are not bundled: they stay external, as with `uv run grtl`.
from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules

datas = collect_data_files("graphical_rtl")
# pyslang's extension loads the nanobind runtime from a separate package at import time,
# which static analysis does not see.
binaries = collect_dynamic_libs("pyslang") + collect_dynamic_libs("nanobind_backend")
hiddenimports = (collect_submodules("pyslang") + collect_submodules("nanobind_backend")
                 + collect_submodules("graphical_rtl"))

a = Analysis(
    ["grtl_main.py"],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=["tkinter"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="grtl",
    console=True,
    upx=False,
)

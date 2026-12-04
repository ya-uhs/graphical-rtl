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
# The process code page is UTF-8: slang (C++) turns paths into text in that code page, and
# Windows' own (cp1252, cp932) cannot hold every name, e.g. C:\設計 on an English Windows.
# The rest is PyInstaller's default manifest.
manifest = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<assembly xmlns="urn:schemas-microsoft-com:asm.v1" manifestVersion="1.0">
  <compatibility xmlns="urn:schemas-microsoft-com:compatibility.v1">
    <application>
      <supportedOS Id="{e2011457-1546-43c5-a5fe-008deee3d3f0}"></supportedOS>
      <supportedOS Id="{35138b9a-5d96-4fbd-8e2d-a2440225f93a}"></supportedOS>
      <supportedOS Id="{4a2f28e3-53b9-4441-ba9c-d69d4a4a6e38}"></supportedOS>
      <supportedOS Id="{1f676c76-80e1-4239-95bb-83d0f6d0da78}"></supportedOS>
      <supportedOS Id="{8e0f7a12-bfb3-4fe8-b9a5-48fd50a15a9a}"></supportedOS>
    </application>
  </compatibility>
  <application xmlns="urn:schemas-microsoft-com:asm.v3">
    <windowsSettings>
      <longPathAware xmlns="http://schemas.microsoft.com/SMI/2016/WindowsSettings">true</longPathAware>
      <activeCodePage xmlns="http://schemas.microsoft.com/SMI/2019/WindowsSettings">UTF-8</activeCodePage>
    </windowsSettings>
  </application>
</assembly>
"""
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="grtl",
    console=True,
    manifest=manifest,
    upx=False,
)

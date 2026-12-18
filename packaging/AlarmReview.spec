# PyInstaller onedir build for the Windows x86 MCP executable.

from pathlib import Path

project_root = Path(SPECPATH).parent
datas = [
    (str(project_root / "client" / "static"), "client/static"),
    (str(project_root / "docs"), "docs"),
    (str(project_root / "config.example.yaml"), "."),
]

a = Analysis(
    [str(project_root / "mcp_entry.py")],
    pathex=[str(project_root)],
    binaries=[],
    datas=datas,
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="AlarmReview",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=True,
)

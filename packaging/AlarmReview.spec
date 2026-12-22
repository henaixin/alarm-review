# PyInstaller onedir build for the Windows x86 client executable.

from pathlib import Path

project_root = Path(SPECPATH).parent
datas = [
    (str(project_root / "client" / "static"), "client/static"),
    (str(project_root / "docs"), "docs"),
    (str(project_root / "config.example.yaml"), "."),
]

a = Analysis(
    [str(project_root / "alarm_review_entry.py")],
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
    [],
    name="AlarmReview",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=True,
    exclude_binaries=True,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    name="AlarmReview",
)

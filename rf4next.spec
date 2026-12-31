# -*- mode: python ; coding: utf-8 -*-
# 鱼显雷达单文件打包配置（PyInstaller）
# 只打运行必需的内置数据与注入 DLL；tests/、preview_*.png、日志、__pycache__ 一律不进包。

from pathlib import Path

ROOT = Path(SPECPATH)

datas = [
    (str(ROOT / "rf4next" / "data" / "gear_catalog.json"), "rf4next/data"),
    (str(ROOT / "rf4next" / "data" / "game_layout.json"), "rf4next/data"),
    (str(ROOT / "rf4next" / "data" / "fish_weights.json"), "rf4next/data"),
    (str(ROOT / "data" / "species_user.json"), "data"),
    (str(ROOT / "rf4next" / "data" / "app.ico"), "rf4next/data"),
]

binaries = [
    (str(ROOT / "native" / "op_c_api_x64.dll"), "native"),
]

excludes = [
    "pytest", "_pytest", "py", "tests",
    "numpy", "matplotlib", "pandas", "scipy",
    "tkinter", "unittest", "pydoc", "doctest",
    "PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtQuickWidgets",
    "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.QtWebChannel",
    "PySide6.QtMultimedia", "PySide6.QtMultimediaWidgets",
    "PySide6.Qt3DCore", "PySide6.Qt3DRender", "PySide6.QtCharts",
    "PySide6.QtSql", "PySide6.QtTest", "PySide6.QtBluetooth",
    "PySide6.QtNfc", "PySide6.QtPositioning", "PySide6.QtSensors",
    "PySide6.QtSerialPort", "PySide6.QtTextToSpeech", "PySide6.QtVirtualKeyboard",
]

a = Analysis(
    [str(ROOT / "run_fish_radar.py")],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="RF4鱼显雷达",
    icon=str(ROOT / "rf4next" / "data" / "app.ico"),
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

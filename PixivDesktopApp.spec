# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller build recipe: windowed Windows application folder.

Build from the repository root:
    python -m PyInstaller --noconfirm --clean PixivDesktopApp.spec
The output is dist/PixivDesktopApp/ containing PixivDesktopApp.exe and the
_internal dependency folder (Python, PySide6, Pillow, ...).  Using a folder
bundle avoids unpacking Python DLLs into %TEMP% on every launch, which is
both faster and far more reliable with antivirus / security software.
User data (data/, downloads/, ...) is stored next to the executable.
"""
from PyInstaller.utils.hooks import collect_all
import os as _os
import ssl as _ssl

datas = [("assets/app.ico", "assets")]
# Some bundled Python runtimes ship a patched ssl.py that loads an extra
# sibling CA file. Include it when present so frozen builds keep HTTPS working.
_ssl_dir = _os.path.dirname(getattr(_ssl, "__file__", "") or "")
_extra_ca = _os.path.join(_ssl_dir, "codex-rejected-cas.pem")
if _ssl_dir and _os.path.exists(_extra_ca):
    datas.append((_extra_ca, "."))
binaries = []
hiddenimports = [
    "concurrent.futures.process",
    "multiprocessing",
    "pixivpy3",
    "cloudscraper",
    "socks",
    "requests",
    "PIL",
    "PIL.ImageFilter",
    "PIL.ImageOps",
    "PIL.ImageDraw",
    "numpy",
    "PySide6.QtSvg",
    "ui.booru_login_dialog",
    "ui.blacklist_dialog",
    "ui.login_dialog",
    "ui.duplicate_review",
    "providers.atfbooru_provider",
    "providers.booru_base",
]
for package in ("pixivpy3",):
    pkg_datas, pkg_binaries, pkg_hidden = collect_all(package)
    datas += pkg_datas
    binaries += pkg_binaries
    hiddenimports += pkg_hidden

excludes = [
    "tkinter",
    "unittest",
    "pydoc",
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebEngineWidgets",
    "PySide6.QtWebEngineQuick",
    "PySide6.QtPdf",
    "PySide6.QtPdfWidgets",
    "PySide6.QtQml",
    "PySide6.QtQuick",
    "PySide6.QtQuickWidgets",
    "PySide6.QtQuick3D",
    "PySide6.Qt3DCore",
    "PySide6.Qt3DRender",
    "PySide6.Qt3DInput",
    "PySide6.Qt3DLogic",
    "PySide6.Qt3DExtras",
    "PySide6.Qt3DAnimation",
    "PySide6.QtMultimedia",
    "PySide6.QtMultimediaWidgets",
    "PySide6.QtSql",
    "PySide6.QtTest",
    "PySide6.QtDesigner",
    "PySide6.QtHelp",
    "PySide6.QtOpenGL",
    "PySide6.QtOpenGLWidgets",
    "PySide6.QtCharts",
    "PySide6.QtDataVisualization",
    "PySide6.QtGraphs",
    "PySide6.QtPositioning",
    "PySide6.QtLocation",
    "PySide6.QtSensors",
    "PySide6.QtSerialPort",
    "PySide6.QtWebSockets",
    "PySide6.QtWebChannel",
    "PySide6.QtBluetooth",
    "PySide6.QtNfc",
    "PySide6.QtRemoteObjects",
    "PySide6.QtScxml",
    "PySide6.QtStateMachine",
    "PySide6.QtNetworkAuth",
    "PySide6.QtHttpServer",
    "PySide6.QtSpatialAudio",
    "PySide6.QtTextToSpeech",
]

a = Analysis(
    ["main.py"],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="PixivDesktopApp",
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
    icon="assets/app.ico",
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="PixivDesktopApp",
)

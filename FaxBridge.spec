# -*- mode: python ; coding: utf-8 -*-
"""
PyInstaller spec for FaxBridge.

Build command (run from the faxbridge/ directory):
    pyinstaller FaxBridge.spec

Output: dist/FaxBridge/FaxBridge.exe  (folder-based distribution)
        dist/FaxBridge_onefile/FaxBridge.exe  (single-file, slower cold start)
"""
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

block_cipher = None

# customtkinter ships its own theme/image assets — must be bundled
ctk_datas = collect_data_files("customtkinter")

a = Analysis(
    ["main.py"],
    pathex=[],
    binaries=[],
    datas=ctk_datas + [("assets", "assets")],
    hiddenimports=[
        # watchdog Windows backend
        "watchdog.observers.winapi",
        "watchdog.events",
        # pywin32
        "win32api",
        "win32gui",
        "win32con",
        "win32print",
        "win32process",
        "pywintypes",
        # tray
        "pystray",
        "pystray._win32",
        # image
        "PIL",
        "PIL.Image",
        "PIL.ImageDraw",
        "PIL.ImageWin",
        # PDF rendering
        "fitz",
        # app modules
        "version",
        "updater",
        "outbound.winfax",
        "ui.dialogs.confirm_fax",
        # customtkinter internal
        "customtkinter.windows",
        "customtkinter.windows.widgets",
        "customtkinter.windows.widgets.scaling",
        "customtkinter.windows.widgets.theme",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["matplotlib", "numpy", "scipy", "pandas"],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

# ── Folder distribution (recommended — faster startup) ───────────────────────
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="FaxBridge",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,                # no console window
    disable_windowed_traceback=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon="assets/icon.ico",       # provide a real .ico before building
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name="FaxBridge",
)

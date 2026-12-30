# -*- mode: python ; coding: utf-8 -*-

import sys
from PyInstaller.utils.hooks import collect_all

IS_WIN = sys.platform == "win32"

datas = [
    ("flow/ui", "flow/ui"),
    ("favicon.svg", "."),
    ("faviconOff.svg", "."),
    ("faviconCursorBlock.svg", "."),
    ("favicon.ico", "."),
    ("faviconOff.ico", "."),
    ("faviconCursorBlock.ico", "."),
    ("Icon.png", "."),
    ("IconOff.png", "."),
    ("IconCursorBlcok.png", "."),
]
binaries = []
hiddenimports = [
    "flow",
    "flow.webview_gui",
    "flow.gui",
    "flow.service",
    "flow.config",
    "flow.logger",
    "flow.tray",
    "flow.discovery",
    "flow.protocol",
    "flow.clipboard_hub",
    "flow.clipboard_win",
    "flow.clipboard_linux",
    "flow.clipboard_crypto",
    "flow.audio_stream",
    "flow.input_kvm",
    "flow.input_injector",
    "flow.linux_keys",
    "flow.linux_input",
    "flow.linux_host_hook",
    "flow.hotkeys",
    "flow.updater",
    "flow.win_service",
    "flow.theme",
    "cryptography.hazmat.primitives.ciphers.aead",
    "cryptography.hazmat.primitives.asymmetric.x25519",
    "cryptography.hazmat.primitives.kdf.hkdf",
]
if IS_WIN:
    hiddenimports.append("winreg")
    collect_pkgs = ("webview", "cryptography")
    linux_excludes = []
else:
    hiddenimports += [
        "webview",
        "webview.platforms.gtk",
        "evdev",
        "pystray",
        "PIL",
        "PIL.Image",
    ]
    collect_pkgs = ("cryptography",)
    linux_excludes = [
        "PyQt5",
        "PyQt6",
        "PySide2",
        "PySide6",
        "qtpy",
        "tkinter",
        "matplotlib",
        "numpy",
        "scipy",
        "pandas",
        "IPython",
        "jupyter",
        "pytest",
        "sphinx",
        "webview.platforms.qt",
        "webview.platforms.cocoa",
        "webview.platforms.winforms",
        "webview.platforms.edgechromium",
        "webview.platforms.mshtml",
        "webview.platforms.android",
        "webview.platforms.cef",
    ]

for pkg in collect_pkgs:
    try:
        pkg_datas, pkg_bins, pkg_hidden = collect_all(pkg)
        datas += pkg_datas
        binaries += pkg_bins
        hiddenimports += pkg_hidden
    except Exception:
        pass

a = Analysis(
    ["main.py"],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=linux_excludes,
    noarchive=False,
)

# No Linux, remove bibliotecas gigantes do sistema (WebKitGTK, GTK, Mesa, LLVM, ICU, X11, etc.)
# que já vêm instaladas via Depends: no pacote .deb — reduz o .deb de ~287 MB para ~18 MB.
if not IS_WIN:
    _LINUX_SYSTEM_LIB_PREFIXES = (
        "libwebkit",
        "libjavascriptcore",
        "libgtk-",
        "libgdk-",
        "libgio-",
        "libgobject-",
        "libglib-",
        "libgmodule-",
        "libgthread-",
        "libharfbuzz",
        "libpango",
        "libcairo",
        "libpixman",
        "libatk",
        "libatspi",
        "libepoxy",
        "libwayland",
        "libX",
        "libxcb",
        "libxkb",
        "libGL",
        "libEGL",
        "libvulkan",
        "libdrm",
        "libgbm",
        "libLLVM",
        "libicudata",
        "libicuuc",
        "libicui18n",
        "libgst",
        "libgstreamer",
        "libpulse",
        "libpipewire",
        "libasound",
        "libfontconfig",
        "libfreetype",
        "libsoup",
        "libsqlite3",
        "libxml2",
        "libxslt",
        "libstdc++",
        "libgcc_s",
        "libQt",
        "libshiboken",
        "libpyside",
    )
    a.binaries = [
        b for b in a.binaries
        if not any(b[0].split("/")[-1].startswith(p) for p in _LINUX_SYSTEM_LIB_PREFIXES)
    ]

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Flow",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    uac_admin=IS_WIN,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon="favicon.ico" if IS_WIN else None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name="Flow",
)

from pathlib import Path

from PyInstaller.building.build_main import Analysis, PYZ, EXE


# 只打包 ADB 运行所需的文件，避免把 fastboot/sqlite3 等无关工具带入单文件 exe。
PLATFORM_TOOLS_DIR = Path("vendor/platform-tools")
PLATFORM_TOOLS_FILES = [
    "adb.exe",
    "AdbWinApi.dll",
    "AdbWinUsbApi.dll",
    "NOTICE.txt",
    "source.properties",
]
MISSING_PLATFORM_TOOLS = [
    name for name in PLATFORM_TOOLS_FILES
    if not (PLATFORM_TOOLS_DIR / name).is_file()
]
if MISSING_PLATFORM_TOOLS:
    raise FileNotFoundError(f"打包缺少 ADB 必需文件：{', '.join(MISSING_PLATFORM_TOOLS)}")

VENDOR_DATAS = [
    (str(PLATFORM_TOOLS_DIR / name), "vendor/platform-tools")
    for name in PLATFORM_TOOLS_FILES
]

a = Analysis(
    ["app.py"],
    pathex=["."],
    binaries=[],
    datas=[("assets", "assets"), *VENDOR_DATAS],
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
    name="ADB电量记录仪",
    icon="assets/icons/app.ico",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

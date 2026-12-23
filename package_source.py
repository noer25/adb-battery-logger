from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile


ROOT = Path(__file__).resolve().parent
OUTPUT = ROOT / "dist" / "ADB电量记录仪_完整源码.zip"
INCLUDE_FILES = [
    "app.py", "build.spec", "requirements.txt", "requirements-dev.txt",
    "启动软件.bat", "package_source.py", "README.md",
]
INCLUDE_DIRS = ["battery_logger", "assets", "tests"]
# 与 build.spec 保持一致：只分发 ADB 运行必需的 5 个文件，不带入 fastboot、sqlite3 等无关工具。
VENDOR_PLATFORM_FILES = [
    "adb.exe",
    "AdbWinApi.dll",
    "AdbWinUsbApi.dll",
    "NOTICE.txt",
    "source.properties",
]


def main() -> None:
    missing = [name for name in VENDOR_PLATFORM_FILES if not (ROOT / "vendor" / "platform-tools" / name).is_file()]
    if missing:
        raise FileNotFoundError(f"缺少 ADB 运行必需文件：{', '.join(missing)}")

    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(OUTPUT, "w", ZIP_DEFLATED) as archive:
        for relative in INCLUDE_FILES:
            archive.write(ROOT / relative, relative)
        for directory in INCLUDE_DIRS:
            for path in sorted((ROOT / directory).rglob("*")):
                if not path.is_file():
                    continue
                if "__pycache__" in path.parts or ".pytest_cache" in path.parts or path.suffix in {".pyc", ".pyo"}:
                    continue
                archive.write(path, path.relative_to(ROOT).as_posix())
        for name in VENDOR_PLATFORM_FILES:
            relative = Path("vendor/platform-tools") / name
            archive.write(ROOT / relative, relative.as_posix())
    print(OUTPUT)


if __name__ == "__main__":
    main()

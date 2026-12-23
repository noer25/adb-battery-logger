from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile


ROOT = Path(__file__).resolve().parent
OUTPUT = ROOT / "dist" / "ADB电量记录仪_完整源码.zip"
INCLUDE_FILES = ["app.py", "build.spec", "requirements.txt", "启动软件.bat", "package_source.py", "README.md"]
INCLUDE_DIRS = ["battery_logger", "assets", "tests", "vendor/platform-tools"]


def main() -> None:
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(OUTPUT, "w", ZIP_DEFLATED) as archive:
        for relative in INCLUDE_FILES:
            archive.write(ROOT / relative, relative)
        for directory in INCLUDE_DIRS:
            for path in sorted((ROOT / directory).rglob("*")):
                if not path.is_file() or "__pycache__" in path.parts or path.suffix in {".pyc", ".pyo"}:
                    continue
                archive.write(path, path.relative_to(ROOT).as_posix())
    print(OUTPUT)


if __name__ == "__main__":
    main()

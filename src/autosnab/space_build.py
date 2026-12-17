import argparse
import shutil
import zipfile
from pathlib import Path

STATIC_DIR = Path(__file__).resolve().parent / "static"
DEFAULT_OUTPUT_DIR = Path("dist/space")
DEFAULT_ZIP_PATH = Path("dist/autosnab-space.zip")
REDIRECTS_CONTENT = "/* /index.html 200\n"

MAX_FILES = 512
MAX_PATH_LENGTH = 512
MAX_ARCHIVE_BYTES = 250_000_000


def _build_file_map(static_dir: Path) -> dict[str, bytes]:
    index_path = static_dir / "index.html"
    if not index_path.is_file():
        raise FileNotFoundError(f"Missing index.html in {static_dir}")

    files: dict[str, bytes] = {}
    for source in sorted(static_dir.rglob("*")):
        if not source.is_file():
            continue
        relative = source.relative_to(static_dir).as_posix()
        archive_path = (
            "index.html" if relative == "index.html" else f"static/{relative}"
        )
        if len(archive_path) > MAX_PATH_LENGTH:
            raise ValueError(f"Path is too long: {archive_path}")
        files[archive_path] = source.read_bytes()

    files["_redirects"] = REDIRECTS_CONTENT.encode("utf-8")

    if len(files) > MAX_FILES:
        raise ValueError(f"Too many files: {len(files)} > {MAX_FILES}")
    total_bytes = sum(len(data) for data in files.values())
    if total_bytes > MAX_ARCHIVE_BYTES:
        raise ValueError(f"Site is too large: {total_bytes} > {MAX_ARCHIVE_BYTES}")
    return files


def _reset_directory(directory: Path) -> Path:
    resolved = directory.resolve()
    if resolved == Path(resolved.anchor) or resolved == Path.home().resolve():
        raise ValueError(f"Refusing to clear directory: {resolved}")
    if resolved == STATIC_DIR.resolve():
        raise ValueError(f"Refusing to clear static directory: {resolved}")
    if resolved.exists():
        shutil.rmtree(resolved)
    resolved.mkdir(parents=True)
    return resolved


def build_space_site(
    output_dir: Path = DEFAULT_OUTPUT_DIR,
    static_dir: Path = STATIC_DIR,
) -> Path:
    files = _build_file_map(static_dir)
    site_dir = _reset_directory(output_dir)
    for archive_path, data in sorted(files.items()):
        target = site_dir / archive_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    return site_dir


def build_space_zip(site_dir: Path, zip_path: Path = DEFAULT_ZIP_PATH) -> Path:
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(site_dir.rglob("*")):
            if path.is_file():
                archive.write(path, arcname=path.relative_to(site_dir).as_posix())
    if zip_path.stat().st_size > MAX_ARCHIVE_BYTES:
        zip_path.unlink()
        raise ValueError(f"Archive is too large: {MAX_ARCHIVE_BYTES}")
    return zip_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="autosnab-space-build",
        description="Build a static Space frontend directory and ZIP archive.",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_OUTPUT_DIR,
        help="Directory for the unpacked Space site (default: dist/space)",
    )
    parser.add_argument(
        "--zip",
        type=Path,
        default=DEFAULT_ZIP_PATH,
        help="Path to the output ZIP archive (default: dist/autosnab-space.zip)",
    )
    args = parser.parse_args(argv)

    site_dir = build_space_site(args.output_dir)
    zip_path = build_space_zip(site_dir, args.zip)
    print(f"Site directory: {site_dir}")
    print(f"ZIP archive: {zip_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

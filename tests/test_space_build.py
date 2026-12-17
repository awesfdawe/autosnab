import zipfile
from pathlib import Path

import pytest

from autosnab.space_build import REDIRECTS_CONTENT, build_space_site, build_space_zip


def _make_static_dir(tmp_path: Path) -> Path:
    static_dir = tmp_path / "static"
    (static_dir / "nested").mkdir(parents=True)
    (static_dir / "index.html").write_text("<html></html>", encoding="utf-8")
    (static_dir / "styles.css").write_text("body {}", encoding="utf-8")
    (static_dir / "app.js").write_text("console.log(1);", encoding="utf-8")
    (static_dir / "nested" / "logo.svg").write_text("<svg/>", encoding="utf-8")
    return static_dir


def test_build_space_site_layout(tmp_path: Path) -> None:
    static_dir = _make_static_dir(tmp_path)
    site_dir = build_space_site(tmp_path / "site", static_dir)

    assert (site_dir / "index.html").read_text(encoding="utf-8") == "<html></html>"
    assert (site_dir / "_redirects").read_text(encoding="utf-8") == REDIRECTS_CONTENT
    assert (site_dir / "static" / "styles.css").is_file()
    assert (site_dir / "static" / "app.js").is_file()
    assert (site_dir / "static" / "nested" / "logo.svg").is_file()
    assert not (site_dir / "styles.css").exists()


def test_build_space_zip_layout(tmp_path: Path) -> None:
    static_dir = _make_static_dir(tmp_path)
    site_dir = build_space_site(tmp_path / "site", static_dir)
    zip_path = build_space_zip(site_dir, tmp_path / "out" / "space.zip")

    with zipfile.ZipFile(zip_path) as archive:
        assert sorted(archive.namelist()) == [
            "_redirects",
            "index.html",
            "static/app.js",
            "static/nested/logo.svg",
            "static/styles.css",
        ]
        assert archive.read("_redirects").decode("utf-8") == REDIRECTS_CONTENT


def test_build_space_site_requires_index(tmp_path: Path) -> None:
    static_dir = tmp_path / "static"
    static_dir.mkdir()

    with pytest.raises(FileNotFoundError):
        build_space_site(tmp_path / "site", static_dir)

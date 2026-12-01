from __future__ import annotations

import io
import zipfile

import pytest

try:
    from repoverse_engine.archive_scanner import scan_zip_bytes
    from repoverse_engine.github_scanner import ScanError
except ImportError:
    from archive_scanner import scan_zip_bytes
    from github_scanner import ScanError


def _zip_bytes(entries: dict[str, str]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, body in entries.items():
            archive.writestr(name, body)
    return buffer.getvalue()


def test_scan_zip_builds_a_city():
    data = _zip_bytes(
        {
            "demo/app.py": "def hello():\n    return 1\n",
            "demo/readme.md": "# demo\n",
        }
    )
    graph = scan_zip_bytes(data)
    assert graph["root"]
    assert any(node["id"].endswith("app.py") for node in graph["nodes"])


def test_rejects_zip_slip():
    data = _zip_bytes({"../outside.py": "x = 1\n"})
    with pytest.raises(ScanError) as caught:
        scan_zip_bytes(data)
    assert caught.value.code == "invalidArchive"


def test_rejects_non_zip():
    with pytest.raises(ScanError) as caught:
        scan_zip_bytes(b"not a zip")
    assert caught.value.code == "invalidArchive"

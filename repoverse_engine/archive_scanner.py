"""Scan a user-uploaded zip the same way GitHub tarballs are scanned.

Cloud deployments cannot read the visitor's disk. The zip is the substitute:
extract into a temp directory, hand off to `scan_repository`, then delete.
"""

from __future__ import annotations

import io
import shutil
import tempfile
import zipfile
from collections.abc import Callable
from pathlib import Path

try:
    from .github_scanner import MAX_TAR_MEMBERS, ScanError, _find_repo_root
    from .parser import SKIPPED_DIRECTORIES, scan_repository
except ImportError:
    from github_scanner import MAX_TAR_MEMBERS, ScanError, _find_repo_root
    from parser import SKIPPED_DIRECTORIES, scan_repository

# Matches nginx after deploy; compressed source without node_modules.
MAX_UPLOAD_BYTES = 32 * 1024 * 1024
MAX_UNCOMPRESSED_BYTES = 150_000 * 1024


def _skip_member(name: str) -> bool:
    parts = Path(name.replace("\\", "/")).parts
    return any(part in SKIPPED_DIRECTORIES for part in parts)


def _safe_name(name: str, destination: Path) -> Path | None:
    """Return the write path, or None to skip. Raises on zip-slip."""

    if not name or name.endswith("/"):
        return None
    if _skip_member(name):
        return None

    relative = Path(name.replace("\\", "/"))
    if relative.is_absolute() or ".." in relative.parts:
        raise ScanError("invalidArchive", "Arsivde guvensiz bir yol var.")

    target = (destination / relative).resolve()
    dest = destination.resolve()
    if target != dest and dest not in target.parents:
        raise ScanError("invalidArchive", "Arsivde guvensiz bir yol var.")
    return target


def scan_zip_bytes(data: bytes, report: Callable[[str], None] | None = None) -> dict:
    if report is None:
        report = lambda _stage: None  # noqa: E731

    if len(data) > MAX_UPLOAD_BYTES:
        raise ScanError("repoTooLarge", "Yuklenen arsiv izin verilen boyutu asiyor.")

    buffer = io.BytesIO(data)
    if not zipfile.is_zipfile(buffer):
        raise ScanError("invalidArchive", "Bu bir zip dosyasi degil.")
    buffer.seek(0)

    report("downloading")
    tmp = Path(tempfile.mkdtemp(prefix="repoverse-upload-"))
    try:
        with zipfile.ZipFile(buffer) as archive:
            infos = [info for info in archive.infolist() if not info.is_dir()]
            if len(infos) > MAX_TAR_MEMBERS:
                raise ScanError("repoTooLarge", "Arsivdeki dosya sayisi izin verilen sinirin uzerinde.")

            uncompressed = 0
            written = 0
            for info in infos:
                if info.file_size < 0:
                    raise ScanError("invalidArchive", "Arsivde guvensiz bir yol var.")
                target = _safe_name(info.filename, tmp)
                if target is None:
                    continue
                uncompressed += info.file_size
                if uncompressed > MAX_UNCOMPRESSED_BYTES:
                    raise ScanError("repoTooLarge", "Arsiv acilinca izin verilen boyutu asiyor.")

                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(info) as source, target.open("wb") as dest:
                    shutil.copyfileobj(source, dest, length=1024 * 256)
                written += 1

            if written == 0:
                raise ScanError("invalidArchive", "Arsivde taranacak kaynak dosya yok.")

        report("parsing")
        root = _find_repo_root(tmp)
        report("building")
        graph = scan_repository(root)
        graph["root"] = root.name
        return graph
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

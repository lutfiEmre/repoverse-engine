"""Tests for repository parsing, focused on the graph payload shape."""

from __future__ import annotations

from pathlib import Path

import pytest

try:
    from repoverse_engine import parser
except ImportError:  # pragma: no cover - fallback when run from the package directory
    import parser


PYTHON_SOURCE = '''"""Module docstring."""

import os


class Widget:
    def render(self):
        return "widget"


def helper():
    return Widget()
'''


@pytest.fixture
def sample_repo(tmp_path: Path) -> Path:
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "core.py").write_text(PYTHON_SOURCE)
    (tmp_path / "pkg" / "__init__.py").write_text("")
    (tmp_path / "app.js").write_text("import { x } from './pkg/core';\nfunction boot() {}\n")
    return tmp_path


def test_scan_repository_reports_loc(sample_repo: Path):
    result = parser.scan_repository(sample_repo)
    by_id = {node["id"]: node for node in result["nodes"]}

    assert by_id["pkg/core.py"]["loc"] == PYTHON_SOURCE.count("\n") + 1
    assert by_id["app.js"]["loc"] == 3


def test_empty_file_has_zero_loc(sample_repo: Path):
    result = parser.scan_repository(sample_repo)
    by_id = {node["id"]: node for node in result["nodes"]}

    assert by_id["pkg/__init__.py"]["loc"] == 0


def test_every_node_exposes_city_layout_fields(sample_repo: Path):
    result = parser.scan_repository(sample_repo)

    for node in result["nodes"]:
        # The city view derives building height from `loc`, footprint from the
        # symbol counts and district from the id's path segments.
        assert isinstance(node["loc"], int)
        assert isinstance(node["size_bytes"], int)
        assert isinstance(node["functions"], list)
        assert isinstance(node["classes"], list)
        assert not node["id"].startswith("/")
        assert ".." not in node["id"]


def test_visual_size_still_present_for_constellation(sample_repo: Path):
    result = parser.scan_repository(sample_repo)

    for node in result["nodes"]:
        assert node["size"] >= 4


def test_git_log_avoids_rename_detection(monkeypatch, tmp_path):
    """Rename detection needs blob contents; in a blobless clone that stalls."""

    try:
        from repoverse_engine import git_history
    except ImportError:  # pragma: no cover - fallback when run from the package directory
        import git_history

    (tmp_path / ".git").mkdir()
    captured = {}

    def fake_run(command, **kwargs):
        captured["command"] = command
        captured["env"] = kwargs.get("env", {})

        class Result:
            returncode = 0
            stdout = ""

        return Result()

    monkeypatch.setattr(git_history.subprocess, "run", fake_run)
    git_history.collect_history(tmp_path)

    assert "--no-renames" in captured["command"]
    assert captured["env"]["GIT_NO_LAZY_FETCH"] == "1"


def test_shallow_boundary_commit_is_not_treated_as_a_mass_rewrite(monkeypatch, tmp_path):
    """The grafted root of a shallow clone lists its whole tree as 'added'."""

    try:
        from repoverse_engine import git_history
    except ImportError:  # pragma: no cover - fallback when run from the package directory
        import git_history

    (tmp_path / ".git").mkdir()
    separator = git_history.RECORD_SEPARATOR
    log = (
        f"{separator}1700000000\x1fAda\nrecent.py\n"
        f"{separator}1600000000\x1fGrace\nrecent.py\nuntouched_since.py\n"
    )

    class Result:
        returncode = 0
        stdout = log

    monkeypatch.setattr(git_history.subprocess, "run", lambda *_a, **_k: Result())

    full = git_history.collect_history(tmp_path)
    assert set(full) == {"recent.py", "untouched_since.py"}

    (tmp_path / ".git" / "shallow").write_text("deadbeef\n")
    shallow = git_history.collect_history(tmp_path)

    # The boundary commit's file list is dropped whole: a file that only appears
    # there gets no history rather than a wrong one.
    assert set(shallow) == {"recent.py"}
    assert shallow["recent.py"]["commits"] == 1
    assert shallow["recent.py"]["last_author"] == "Ada"

"""Per-file history extracted from a repository's git log.

This is the layer that turns the city from a picture of *what the code is* into
a picture of *how it lives*. Size and structure are already visible in an
editor; recency, churn and who-touched-what are not, and they are what makes a
map worth returning to.

Everything is read in a single `git log` pass — one subprocess call even for a
repository with tens of thousands of commits.
"""

from __future__ import annotations

import os
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path


# Older history contributes little and costs parse time on huge repositories.
MAX_COMMITS = 3000
GIT_TIMEOUT_SECONDS = 20
RECORD_SEPARATOR = "\x1e"


@dataclass
class FileHistory:
    commits: int = 0
    last_modified: int = 0
    last_author: str = ""
    authors: set[str] = field(default_factory=set)


def _run_git_log(root: Path) -> str | None:
    """Returns the raw log, or None when this is not a usable git checkout."""

    if not (root / ".git").exists():
        return None

    try:
        result = subprocess.run(
            [
                "git",
                "log",
                f"-n{MAX_COMMITS}",
                "--no-merges",
                # Rename detection is on by default and needs blob contents. In
                # a blobless clone (how remote repositories arrive) that turns
                # every commit into a network fetch and the log never finishes.
                # Renames do not change the answer here anyway: this counts
                # touches per path, not file lineage.
                "--no-renames",
                f"--format={RECORD_SEPARATOR}%at%x1f%an",
                "--name-only",
            ],
            cwd=root,
            capture_output=True,
            text=True,
            timeout=GIT_TIMEOUT_SECONDS,
            check=False,
            # Belt and braces: if something still asks for a missing blob, fail
            # fast instead of silently fetching it one object at a time.
            env={**os.environ, "GIT_NO_LAZY_FETCH": "1", "GIT_TERMINAL_PROMPT": "0"},
        )
    except (OSError, subprocess.SubprocessError):
        # git missing, unreadable repo, or a checkout large enough to time out:
        # history is an enhancement, never a reason to fail a scan.
        return None

    if result.returncode != 0:
        return None
    return result.stdout


def collect_history(root: str | Path) -> dict[str, dict]:
    """Maps repo-relative path -> {commits, last_modified, authors}."""

    root = Path(root)
    raw = _run_git_log(root)
    if not raw:
        return {}

    records = [record.strip("\n") for record in raw.split(RECORD_SEPARATOR)]
    records = [record for record in records if record]

    # In a shallow clone the oldest commit has no parent to diff against, so git
    # reports its entire tree as newly added. Left in, every file that has not
    # been touched inside the fetched window would claim that commit's date and
    # a single author — a whole district of the city weathering identically and
    # wrongly. Better to leave those files with no history at all.
    if records and (root / ".git" / "shallow").exists():
        header, _, _ = records[-1].partition("\n")
        records[-1] = header

    histories: dict[str, FileHistory] = {}

    for record in records:
        header, _, body = record.partition("\n")
        timestamp_text, _, author = header.partition("\x1f")
        try:
            timestamp = int(timestamp_text)
        except ValueError:
            continue

        for path in body.split("\n"):
            path = path.strip()
            if not path:
                continue
            entry = histories.setdefault(path, FileHistory())
            entry.commits += 1
            entry.authors.add(author)
            if timestamp > entry.last_modified:
                entry.last_modified = timestamp
                entry.last_author = author

    return {
        path: {
            "commits": entry.commits,
            "last_modified": entry.last_modified,
            "last_author": entry.last_author or None,
            "authors": len(entry.authors),
        }
        for path, entry in histories.items()
    }


def enrich_nodes(nodes: list[dict], root: str | Path) -> dict:
    """Attaches history fields to graph nodes in place and returns a summary.

    Nodes with no history — untracked or newly added files — keep zeroed fields
    rather than being dropped, so the city never loses a building over this.
    """

    history = collect_history(root)
    if not history:
        return {"available": False}

    now = int(time.time())
    touched = 0
    newest = 0

    for node in nodes:
        entry = history.get(node["id"])
        if not entry:
            node["commits"] = 0
            node["authors"] = 0
            node["last_author"] = None
            node["age_days"] = None
            continue

        touched += 1
        node["commits"] = entry["commits"]
        node["authors"] = entry["authors"]
        node["last_author"] = entry.get("last_author")
        last = entry["last_modified"]
        node["age_days"] = max(0, (now - last) // 86400) if last else None
        newest = max(newest, last)

    return {
        "available": True,
        "tracked_files": touched,
        "newest_commit": newest,
    }

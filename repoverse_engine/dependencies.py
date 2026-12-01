"""External dependencies declared by a repository.

The parser resolves imports *within* a repository, which is what draws one
city. This module reads what the repository depends on *outside* itself —
the roads leading out of town — so cities can be linked to each other
instead of each standing alone.

Only declaration files are read, never lockfiles: a lockfile lists the whole
transitive tree, which is thousands of packages nobody chose, while
`package.json` names the handful the authors actually decided on. Nothing
here executes project code or reaches the network; a manifest is treated as
untrusted text and a malformed one yields nothing rather than raising.

Version specifiers are kept verbatim rather than discarded. They were noise
for the map, which only needs a name to draw a road, but they are the whole
question for anything that asks whether a dependency is safe: an advisory is
about `express@4.17.1`, never about `express`. What is kept is the range the
authors declared, not the version that would be installed — those differ, and
the difference belongs to whoever reads it, not to this module.
"""

from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path

#: Enough to show where a project sits in its ecosystem, few enough that the
#: resolver isn't asked to look up a thousand names for one page.
MAX_DEPENDENCIES = 80

#: Manifests can be committed at any size; these are read in full, so a cap
#: keeps a hostile or generated file from being read into memory.
MAX_MANIFEST_BYTES = 512_000

NPM_MANIFEST = "package.json"
PYPROJECT = "pyproject.toml"
REQUIREMENTS = "requirements.txt"
GO_MOD = "go.mod"
CARGO = "Cargo.toml"

#: A requirements line is `name`, optionally with extras, then a version
#: specifier or an environment marker. The specifier is captured; the marker
#: is not, since it says where a dependency applies rather than which one.
_REQUIREMENT = re.compile(
    r"^\s*([A-Za-z0-9._-]+)\s*(?:\[.*?\])?\s*([<>=!~][^;]*)?\s*(?:;.*)?$"
)

#: `require github.com/gin-gonic/gin v1.9.1`, with or without the block form.
_GO_REQUIRE = re.compile(r"^\s*(?:require\s+)?([a-z0-9./_-]+\.[a-z]{2,}/[^\s]+)\s+(v[^\s]+)")


#: A specifier long enough to be prose is not a specifier.
MAX_SPEC_CHARS = 48


def _entry(name: str, ecosystem: str, spec: object) -> dict[str, str]:
    """One dependency, with the version range as the manifest wrote it."""

    entry = {"name": name, "ecosystem": ecosystem}
    if isinstance(spec, str):
        cleaned = spec.strip()
        # `*`, `latest` and `workspace:*` name no version at all, and storing
        # them would make an empty answer look like an answer.
        if cleaned and cleaned not in {"*", "latest", "", "workspace:*"}:
            entry["version"] = cleaned[:MAX_SPEC_CHARS]
    return entry


def _read(path: Path) -> str | None:
    try:
        if path.stat().st_size > MAX_MANIFEST_BYTES:
            return None
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def _npm(root: Path) -> list[dict[str, str]]:
    text = _read(root / NPM_MANIFEST)
    if not text:
        return []
    try:
        manifest = json.loads(text)
    except ValueError:
        return []
    if not isinstance(manifest, dict):
        return []

    entries: list[dict[str, str]] = []
    # devDependencies are deliberately included: a project's test runner and
    # bundler say as much about where it sits as its runtime deps do.
    for field in ("dependencies", "devDependencies", "peerDependencies"):
        section = manifest.get(field)
        if isinstance(section, dict):
            for name, spec in section.items():
                entries.append(_entry(str(name), "npm", spec))
    return entries


def _pypi(root: Path) -> list[dict[str, str]]:
    entries: list[dict[str, str]] = []

    text = _read(root / PYPROJECT)
    if text:
        try:
            manifest = tomllib.loads(text)
        except (tomllib.TOMLDecodeError, ValueError):
            manifest = {}
        project = manifest.get("project") if isinstance(manifest, dict) else None
        if isinstance(project, dict):
            for requirement in project.get("dependencies") or []:
                match = _REQUIREMENT.match(str(requirement))
                if match:
                    entries.append(_entry(match.group(1), "pypi", match.group(2)))

        # Poetry keeps its dependencies somewhere else entirely.
        tool = manifest.get("tool") if isinstance(manifest, dict) else None
        poetry = tool.get("poetry") if isinstance(tool, dict) else None
        if isinstance(poetry, dict):
            section = poetry.get("dependencies")
            if isinstance(section, dict):
                for name, spec in section.items():
                    if str(name).lower() == "python":
                        continue
                    # Poetry allows a table here — {version = "^1.2", extras = [...]}.
                    if isinstance(spec, dict):
                        spec = spec.get("version")
                    entries.append(_entry(str(name), "pypi", spec))

    text = _read(root / REQUIREMENTS)
    if text:
        for line in text.splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith(("#", "-")):
                continue
            match = _REQUIREMENT.match(stripped)
            if match:
                entries.append(_entry(match.group(1), "pypi", match.group(2)))

    return entries


def _go(root: Path) -> list[dict[str, str]]:
    text = _read(root / GO_MOD)
    if not text:
        return []

    entries: list[dict[str, str]] = []
    for line in text.splitlines():
        if line.strip().startswith("module "):
            continue
        match = _GO_REQUIRE.match(line)
        if not match:
            continue
        path = match.group(1)
        entry = _entry(path, "go", match.group(2))
        # A Go import path *is* its location, so github.com/owner/repo needs
        # no registry lookup — the neighbour is already named.
        parts = path.split("/")
        if len(parts) >= 3 and parts[0] == "github.com":
            entry["repo"] = f"{parts[1]}/{parts[2]}"
        entries.append(entry)
    return entries


def _crates(root: Path) -> list[dict[str, str]]:
    text = _read(root / CARGO)
    if not text:
        return []
    try:
        manifest = tomllib.loads(text)
    except (tomllib.TOMLDecodeError, ValueError):
        return []

    entries: list[dict[str, str]] = []
    for field in ("dependencies", "dev-dependencies"):
        section = manifest.get(field)
        if isinstance(section, dict):
            for name, spec in section.items():
                # Cargo allows a table here — { version = "1.0", features = [] }.
                if isinstance(spec, dict):
                    spec = spec.get("version")
                entries.append(_entry(str(name), "crates", spec))
    return entries


def read_dependencies(root: str | Path) -> list[dict[str, str]]:
    """Declared external dependencies, deduplicated and capped.

    Manifests are looked for at the repository root only. A manifest nested
    three levels into a monorepo package belongs to that package rather than
    to the repository, and following them all turns one city's roads into
    every road in the project.
    """

    base = Path(root)
    if not base.is_dir():
        return []

    found = _npm(base) + _pypi(base) + _go(base) + _crates(base)

    seen: set[tuple[str, str]] = set()
    unique: list[dict[str, str]] = []
    for entry in found:
        name = entry["name"].strip()
        if not name:
            continue
        key = (entry["ecosystem"], name.lower())
        if key in seen:
            continue
        seen.add(key)
        unique.append(entry)
        if len(unique) >= MAX_DEPENDENCIES:
            break

    return unique

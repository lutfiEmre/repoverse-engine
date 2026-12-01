from pathlib import Path

from repoverse_engine.dependencies import MAX_DEPENDENCIES, read_dependencies


def _write(root: Path, name: str, text: str) -> None:
    (root / name).write_text(text, encoding="utf-8")


def test_reads_npm_dependencies(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "package.json",
        '{"dependencies": {"react": "^18"}, "devDependencies": {"vitest": "^1"}}',
    )

    found = read_dependencies(tmp_path)
    by_name = {entry["name"]: entry for entry in found}

    # The declared range is carried through rather than dropped: the security
    # review has nothing to look up in OSV without a version to ask about.
    assert by_name["react"]["ecosystem"] == "npm"
    assert by_name["react"]["version"] == "^18"
    # Dev dependencies count — they ship in the tree a developer runs.
    assert by_name["vitest"]["ecosystem"] == "npm"
    assert by_name["vitest"]["version"] == "^1"


def test_go_modules_name_their_own_repository(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "go.mod",
        "module example.com/app\n\nrequire (\n\tgithub.com/gin-gonic/gin v1.9.1\n\tgolang.org/x/text v0.14.0\n)\n",
    )

    found = read_dependencies(tmp_path)
    by_name = {entry["name"]: entry for entry in found}

    # An import path is a location, so no registry lookup is needed for it.
    assert by_name["github.com/gin-gonic/gin"]["repo"] == "gin-gonic/gin"
    # Anything not on github.com has no repository to point at.
    assert "repo" not in by_name["golang.org/x/text"]
    # The module's own line is a declaration, not a dependency.
    assert "example.com/app" not in by_name


def test_requirements_strips_versions_extras_and_comments(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "requirements.txt",
        "# comment\nhttpx>=0.27.0,<1.0.0\nuvicorn[standard]>=0.30.0\n\n-r other.txt\n",
    )

    names = [entry["name"] for entry in read_dependencies(tmp_path)]

    assert names == ["httpx", "uvicorn"]


def test_reads_poetry_and_pep621_python_dependencies(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "pyproject.toml",
        '[project]\ndependencies = ["fastapi>=0.115"]\n\n'
        '[tool.poetry.dependencies]\npython = "^3.12"\nrich = "^13"\n',
    )

    names = [entry["name"] for entry in read_dependencies(tmp_path)]

    assert "fastapi" in names
    assert "rich" in names
    # The interpreter is not a package anyone depends on.
    assert "python" not in names


def test_malformed_manifest_yields_nothing_rather_than_raising(tmp_path: Path) -> None:
    _write(tmp_path, "package.json", "{ not json at all")
    _write(tmp_path, "Cargo.toml", "[dependencies\nbroken")

    assert read_dependencies(tmp_path) == []


def test_duplicates_are_collapsed_across_manifests(tmp_path: Path) -> None:
    _write(tmp_path, "requirements.txt", "httpx\nHTTPX\n")
    _write(tmp_path, "pyproject.toml", '[project]\ndependencies = ["httpx"]\n')

    names = [entry["name"] for entry in read_dependencies(tmp_path)]

    assert len(names) == 1


def test_dependency_count_is_capped(tmp_path: Path) -> None:
    packages = {f"pkg-{index}": "^1" for index in range(MAX_DEPENDENCIES + 40)}
    _write(tmp_path, "package.json", '{"dependencies": ' + str(packages).replace("'", '"') + "}")

    assert len(read_dependencies(tmp_path)) == MAX_DEPENDENCIES


def test_oversized_manifest_is_skipped(tmp_path: Path) -> None:
    _write(tmp_path, "package.json", '{"dependencies": {"real": "1"}}' + " " * 600_000)

    assert read_dependencies(tmp_path) == []


def test_missing_directory_is_not_an_error(tmp_path: Path) -> None:
    assert read_dependencies(tmp_path / "nope") == []

"""Tests for the GitHub repository scanner."""

from __future__ import annotations

import asyncio
import io
import tarfile
from pathlib import Path

import httpx
import pytest

try:
    from repoverse_engine import github_scanner
except ImportError:  # pragma: no cover - fallback when run from the package directory
    import github_scanner


@pytest.mark.parametrize(
    "value,expected",
    [
        ("https://github.com/octocat/Hello-World", ("octocat", "Hello-World", None)),
        ("https://github.com/octocat/Hello-World.git", ("octocat", "Hello-World", None)),
        ("https://github.com/octocat/Hello-World/tree/main", ("octocat", "Hello-World", "main")),
        ("octocat/Hello-World", ("octocat", "Hello-World", None)),
        ("octocat/Hello-World@master", ("octocat", "Hello-World", "master")),
        ("github.com/octocat/Hello-World@master", ("octocat", "Hello-World", "master")),
    ],
)
def test_parse_repo_reference_accepts_common_formats(value, expected):
    assert github_scanner._parse_repo_reference(value) == expected


@pytest.mark.parametrize(
    "value",
    [
        "",
        "https://gitlab.com/owner/repo",
        "not a repo at all !!",
    ],
)
def test_parse_repo_reference_rejects_invalid_input(value):
    with pytest.raises(ValueError):
        github_scanner._parse_repo_reference(value)


def _make_tar(tmp_path: Path, members: list[tuple[str, bytes | None]]) -> tarfile.TarFile:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        for name, content in members:
            info = tarfile.TarInfo(name=name)
            if content is None:
                info.type = tarfile.DIRTYPE
                tar.addfile(info)
            else:
                info.size = len(content)
                tar.addfile(info, io.BytesIO(content))
    buffer.seek(0)
    return tarfile.open(fileobj=buffer, mode="r:gz")


def test_safe_extract_rejects_path_traversal(tmp_path):
    tar = _make_tar(tmp_path, [("repo-abc/../../evil.txt", b"pwned")])
    destination = tmp_path / "out"
    destination.mkdir()
    with pytest.raises(ValueError):
        github_scanner._safe_extract(tar, destination)


def test_safe_extract_rejects_absolute_path(tmp_path):
    tar = _make_tar(tmp_path, [("/etc/passwd", b"pwned")])
    destination = tmp_path / "out"
    destination.mkdir()
    with pytest.raises(ValueError):
        github_scanner._safe_extract(tar, destination)


def test_safe_extract_allows_normal_files(tmp_path):
    tar = _make_tar(
        tmp_path,
        [
            ("repo-abc/", None),
            ("repo-abc/main.py", b"print('hi')\n"),
            ("repo-abc/src/", None),
            ("repo-abc/src/util.py", b"def helper():\n    pass\n"),
        ],
    )
    destination = tmp_path / "out"
    destination.mkdir()
    github_scanner._safe_extract(tar, destination)

    assert (destination / "repo-abc" / "main.py").read_text() == "print('hi')\n"
    assert (destination / "repo-abc" / "src" / "util.py").exists()


@pytest.mark.asyncio
async def test_scan_github_repository_end_to_end():
    """Hits the real GitHub API against a small, stable public repo.

    Skipped automatically if outbound network access is unavailable so the
    rest of the suite stays deterministic offline.
    """

    try:
        httpx.get("https://api.github.com", timeout=5)
    except httpx.HTTPError:
        pytest.skip("No outbound network access available")

    result = await github_scanner.scan_github_repository("octocat/Hello-World")

    assert result["mode"] == "github"
    assert result["root"].startswith("github.com/octocat/Hello-World@")
    assert "nodes" in result and "edges" in result
    assert result["meta"]["owner"] == "octocat"
    # This fixture repo has no source files RepoVerse's parser understands,
    # so the interesting assertion is that scanning completes without
    # leaking the server's temp directory path.
    assert "/tmp" not in result["root"] and "repoverse-github-" not in result["root"]


@pytest.mark.asyncio
async def test_scan_github_repository_rejects_oversized_repo(monkeypatch):
    async def fake_fetch_metadata(client, owner, repo):
        return {"size": github_scanner.MAX_REPO_KB + 1, "default_branch": "main"}

    monkeypatch.setattr(github_scanner, "_fetch_repo_metadata", fake_fetch_metadata)

    with pytest.raises(github_scanner.ScanError, match="boyutu") as caught:
        await github_scanner.scan_github_repository("octocat/Hello-World")
    assert caught.value.code == "repoTooLarge"


@pytest.mark.asyncio
async def test_fetch_metadata_names_private_or_missing_repos():
    class FakeResponse:
        status_code = 404

    class FakeClient:
        async def get(self, _url):
            return FakeResponse()

    with pytest.raises(github_scanner.ScanError) as caught:
        await github_scanner._fetch_repo_metadata(FakeClient(), "lutfiEmre", "RepoVerse")
    assert caught.value.code == "repoPrivate"


@pytest.mark.asyncio
async def test_fetch_metadata_names_rate_limits():
    class FakeResponse:
        status_code = 429

    class FakeClient:
        async def get(self, _url):
            return FakeResponse()

    with pytest.raises(github_scanner.ScanError) as caught:
        await github_scanner._fetch_repo_metadata(FakeClient(), "fastapi", "fastapi")
    assert caught.value.code == "githubRateLimit"


@pytest.mark.asyncio
async def test_history_clone_rejects_refs_that_could_be_read_as_git_options(tmp_path):
    """A ref reaches a git command line; only tame refs are allowed through."""

    for ref in ["--upload-pack=touch /tmp/pwned", "-o something", "ref with space", "a" * 200]:
        assert await github_scanner._clone_history("octocat", "Hello-World", ref, tmp_path / "h") is None


@pytest.mark.asyncio
async def test_history_clone_returns_none_without_git(monkeypatch, tmp_path):
    monkeypatch.setattr(github_scanner.shutil, "which", lambda _name: None)
    assert await github_scanner._clone_history("octocat", "Hello-World", "main", tmp_path / "h") is None


def test_history_clone_fetches_no_file_contents_and_no_working_tree():
    """The whole point: commits and trees, never blobs, never a checkout."""

    command = github_scanner._history_clone_command(
        "octocat", "Hello-World", "main", Path("/tmp/h"), False
    )

    assert "--filter=blob:none" in command
    assert "--no-checkout" in command
    assert f"--depth={github_scanner.MAX_COMMITS}" in command
    assert "--branch=main" in command
    assert not any("credential.helper" in part for part in command)


def test_private_repo_token_never_reaches_the_command_line():
    """A token in argv is a token in every `ps` on the machine."""

    command = github_scanner._history_clone_command(
        "octocat", "Secret-World", "main", Path("/tmp/h"), True
    )
    joined = " ".join(command)

    assert "credential.helper=" in joined
    # The helper reads the value out of the environment; the value itself is
    # nowhere in the arguments.
    assert "REPOVERSE_GH_TOKEN" in joined
    assert "x-access-token" in joined


@pytest.mark.asyncio
async def test_private_repo_token_is_passed_to_git_through_the_environment(monkeypatch, tmp_path):
    captured = {}

    class FailingProcess:
        returncode = 1

        async def wait(self):
            return 1

    async def fake_exec(*command, **kwargs):
        captured["command"] = " ".join(command)
        captured["env"] = kwargs.get("env", {})
        return FailingProcess()

    monkeypatch.setattr(github_scanner.shutil, "which", lambda _name: "/usr/bin/git")
    monkeypatch.setattr(github_scanner.asyncio, "create_subprocess_exec", fake_exec)
    await github_scanner._clone_history(
        "octocat", "Secret-World", "main", tmp_path / "h", token="ghu_supersecret"
    )

    assert captured["env"]["REPOVERSE_GH_TOKEN"] == "ghu_supersecret"
    assert "ghu_supersecret" not in captured["command"]


@pytest.mark.asyncio
async def test_slow_history_is_abandoned_rather_than_waited_on(monkeypatch):
    """A stalled commit graph must never hold up a city that is ready to ship."""

    monkeypatch.setattr(github_scanner, "HISTORY_GRACE_SECONDS", 0.05)

    async def never_finishes():
        await asyncio.sleep(30)
        return Path("/nope")

    task = asyncio.create_task(never_finishes())
    nodes = [{"id": "a.py"}]

    meta = await github_scanner._collect_history(task, nodes)

    assert meta == {"available": False, "reason": "timeout"}
    assert task.cancelled() or task.done()
    # The city is untouched: no half-applied history fields on the nodes.
    assert nodes == [{"id": "a.py"}]


@pytest.mark.asyncio
async def test_failed_history_clone_leaves_no_directory_behind(monkeypatch, tmp_path):
    destination = tmp_path / "history"

    class FailingProcess:
        returncode = 128

        async def wait(self):
            return 128

    async def fake_exec(*_command, **_kwargs):
        destination.mkdir(parents=True, exist_ok=True)
        (destination / "partial").write_text("junk")
        return FailingProcess()

    monkeypatch.setattr(github_scanner.shutil, "which", lambda _name: "/usr/bin/git")
    monkeypatch.setattr(github_scanner.asyncio, "create_subprocess_exec", fake_exec)

    assert await github_scanner._clone_history("octocat", "Hello-World", "main", destination) is None
    assert not destination.exists()


@pytest.mark.asyncio
async def test_history_clone_disables_credential_prompts(monkeypatch, tmp_path):
    """A repo that went private must fail fast, not block a worker on a prompt."""

    captured = {}

    class FailingProcess:
        returncode = 1

        async def wait(self):
            return 1

    async def fake_exec(*command, **kwargs):
        captured["command"] = command
        captured["env"] = kwargs.get("env", {})
        return FailingProcess()

    monkeypatch.setattr(github_scanner.shutil, "which", lambda _name: "/usr/bin/git")
    monkeypatch.setattr(github_scanner.asyncio, "create_subprocess_exec", fake_exec)
    await github_scanner._clone_history("octocat", "Hello-World", "main", tmp_path / "h")

    assert captured["env"]["GIT_TERMINAL_PROMPT"] == "0"
    assert captured["env"]["GIT_ASKPASS"] == ""


def test_build_meta_keeps_what_the_scan_found():
    """Declared dependencies must survive the merge with GitHub's metadata.

    They did not: assigning a fresh dict over the scan's own meta dropped
    them, so every GitHub scan reported a repository with no dependencies
    while local scans of the same code listed them.
    """

    scanned = {"dependencies": [{"name": "httpx", "ecosystem": "pypi"}], "history": {"commits": 3}}

    meta = github_scanner._build_meta(
        scanned,
        {"commits": 9},
        "encode",
        "httpx",
        "master",
        {"description": "d", "stargazers_count": 5, "private": False},
    )

    assert meta["dependencies"] == [{"name": "httpx", "ecosystem": "pypi"}]
    # GitHub's view wins where the two overlap: history here is collected
    # from the clone, not from the parser's own pass.
    assert meta["history"] == {"commits": 9}
    assert meta["owner"] == "encode"
    assert meta["private"] is False


def test_build_meta_survives_a_scan_without_meta():
    meta = github_scanner._build_meta(None, None, "o", "r", "main", {})

    assert meta["owner"] == "o"
    # Nothing to carry over, and callers already treat a missing list as none.
    assert meta.get("dependencies", []) == []


def _client_with(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        headers={"Authorization": "Bearer expired", "User-Agent": "test"},
    )


def test_expired_token_falls_back_to_an_anonymous_read():
    """A rejected credential must not make a public repository unscannable."""

    seen: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers.get("Authorization"))
        if request.headers.get("Authorization"):
            return httpx.Response(401, json={"message": "Bad credentials"})
        return httpx.Response(200, json={"size": 10, "default_branch": "main"})

    async def run():
        async with _client_with(handler) as client:
            return await github_scanner._fetch_metadata_anonymous_on_401(
                client, "pallets", "click", token="expired"
            )

    metadata, token = asyncio.run(run())

    assert metadata["default_branch"] == "main"
    # The bad token is dropped, so the download and clone that follow are
    # anonymous too rather than presenting it again.
    assert token is None
    assert seen == ["Bearer expired", None]


def test_private_repo_still_reports_itself_as_private():
    """Dropping the token must not disguise a genuinely private repository."""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.headers.get("Authorization"):
            return httpx.Response(401, json={"message": "Bad credentials"})
        return httpx.Response(404, json={"message": "Not Found"})

    async def run():
        async with _client_with(handler) as client:
            return await github_scanner._fetch_metadata_anonymous_on_401(
                client, "acme", "secret", token="expired"
            )

    with pytest.raises(github_scanner.ScanError) as caught:
        asyncio.run(run())

    assert caught.value.code == "repoPrivate"


def test_anonymous_401_is_reported_rather_than_retried_forever():
    """With no token to drop, a 401 is surfaced as an auth failure."""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"message": "Bad credentials"})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await github_scanner._fetch_metadata_anonymous_on_401(
                client, "pallets", "click", token=None
            )

    with pytest.raises(github_scanner.ScanError) as caught:
        asyncio.run(run())

    assert caught.value.code == "githubAuth"

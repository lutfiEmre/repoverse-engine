"""GitHub repository scanner.

Gets a public repository onto local disk and reuses `parser.scan_repository`
unchanged — the only new work here is doing that safely, and quickly.

Two things are needed, and they are fetched **separately and in parallel**,
because one of them must never be allowed to delay the other:

* **File contents**, from the tarball. One compressed stream, no protocol
  negotiation. This is what the city is built from, so it is on the critical
  path and gets the fast transport.
* **The commit graph**, from a clone with `--filter=blob:none --no-checkout`.
  This is the city's time layer: cranes on files added this week, weathering on
  files nobody has touched in a year. It needs commits and trees but not a
  single byte of file content — measured on fastapi/fastapi, 3.7s and 4 MB
  against 16.2s and 66 MB for a clone that also checks out a working tree.

The history clone is started first and awaited last, with a short grace period
after parsing finishes. If it is slow, it is abandoned and the city ships
without its time layer; a visitor never waits on it.

This module is also the intended entry point for a future "upload a zip"
feature: whatever produces a local directory of source files can hand off
to `scan_repository` the same way.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import re
import shutil
import tarfile
import tempfile
from pathlib import Path
from urllib.parse import urlparse

import httpx

try:  # Supports both `uvicorn main:app` and `uvicorn backend.main:app`.
    from .git_history import MAX_COMMITS, enrich_nodes
    from .parser import scan_repository
except ImportError:
    from git_history import MAX_COMMITS, enrich_nodes
    from parser import scan_repository


GITHUB_API = "https://api.github.com"
CODELOAD = "https://codeload.github.com"
USER_AGENT = "RepoVerse/0.2 github repository scanner"

MAX_REPO_KB = 150_000  # ~150 MB uncompressed, per the GitHub API's `size` field
MAX_DOWNLOAD_BYTES = 100_000_000
MAX_TAR_MEMBERS = 40_000


class ScanError(ValueError):
    """A scan failure the UI can name, not just print."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code

# Hard ceiling on the history clone itself.
HISTORY_CLONE_TIMEOUT_SECONDS = 25
# How long the finished parse will wait for a commit graph that has not arrived
# yet. This is the *only* latency history can ever add to a scan, and it is
# usually zero: the clone is started first and normally finishes during the
# tarball download.
HISTORY_GRACE_SECONDS = 6
# A ref is passed to git as a value, never as a bare argument, but anything
# outside this set is unusual enough that skipping history is safer than
# guessing.
_SAFE_REF_RE = re.compile(r"^[A-Za-z0-9._\-/]{1,120}$")

_REPO_PATH_RE = re.compile(
    r"^(?P<owner>[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?)/"
    r"(?P<repo>[A-Za-z0-9._-]+?)"
    r"(?:\.git)?"
    # Accepts github.com/o/r/tree/{ref} and the "owner/repo@ref" shorthand
    # this module itself emits as `root` — round-tripping our own output
    # (e.g. a re-submitted or copy-pasted scan result) must not 400.
    r"(?:(?:/(?:tree|blob)/|@)(?P<ref>[^/]+).*)?$"
)


def _parse_repo_reference(value: str) -> tuple[str, str, str | None]:
    """Extract (owner, repo, ref) from a GitHub URL or an `owner/repo` shorthand."""

    value = value.strip()
    if not value:
        raise ValueError("GitHub repository URL bos olamaz.")

    candidate = value
    lowered = candidate.lower()
    if lowered.startswith(("http://", "https://")):
        parsed = urlparse(candidate)
        if parsed.netloc.lower() not in {"github.com", "www.github.com"}:
            raise ValueError("Yalnizca github.com adresleri destekleniyor.")
        candidate = parsed.path.lstrip("/")
    elif lowered.startswith(("github.com/", "www.github.com/")):
        # Scheme-less form — notably the `github.com/{owner}/{repo}@{ref}`
        # string this module's own `scan_github_repository` returns as
        # `root`, which a re-submitted or copy-pasted scan sends back here.
        candidate = candidate.split("/", 1)[1]

    match = _REPO_PATH_RE.match(candidate)
    if not match:
        raise ValueError(f"Gecerli bir GitHub repo adresi degil: {value}")

    owner = match.group("owner")
    repo = match.group("repo")
    ref = match.group("ref")
    return owner, repo, ref


async def _fetch_repo_metadata(client: httpx.AsyncClient, owner: str, repo: str) -> dict:
    response = await client.get(f"{GITHUB_API}/repos/{owner}/{repo}")
    _raise_for_github(response, missing=f"Repo bulunamadi veya private: {owner}/{repo}")
    return response.json()


async def _fetch_metadata_anonymous_on_401(
    client: httpx.AsyncClient, owner: str, repo: str, *, token: str | None
) -> tuple[dict, str | None]:
    """Repo metadata, falling back to an anonymous read when the token is bad.

    A 401 means a credential was sent and GitHub rejected it — an expired
    OAuth token, a revoked PAT, a value with a stray quote in it. None of that
    is a reason to fail: public code needs no credential at all, and the token
    is only ever here to raise a rate limit or reach a private repo.

    Refusing to scan `pallets/click` because *our* service token expired made
    a problem nobody could see from the outside look like the repository's
    fault. So the header comes off the shared client — which fixes the tarball
    download and the history clone behind it too — and the read is retried as
    a stranger. If the repository really was private, the retry 404s and says
    so, which is the honest answer rather than a borrowed one.
    """

    try:
        return await _fetch_repo_metadata(client, owner, repo), token
    except ScanError as exc:
        if exc.code != "githubAuth" or not token:
            raise

    client.headers.pop("Authorization", None)
    return await _fetch_repo_metadata(client, owner, repo), None


def _raise_for_github(response: httpx.Response, *, missing: str) -> None:
    # Distinguished from the rate limit above it: 403 is "this credential may
    # not", 401 is "this is not a credential". They need opposite responses —
    # one waits, the other stops using the token.
    if response.status_code == 401:
        raise ScanError(
            "githubAuth",
            "GitHub kimlik dogrulamasi reddedildi; token gecersiz veya suresi dolmus.",
        )
    if response.status_code in {403, 429}:
        raise ScanError(
            "githubRateLimit",
            "GitHub kota sinirina takildik. Lutfen daha sonra tekrar deneyin.",
        )
    if response.status_code == 404:
        raise ScanError("repoPrivate", missing)
    response.raise_for_status()


def _safe_extract(tar: tarfile.TarFile, destination: Path) -> None:
    """Extract ``tar`` into ``destination``, rejecting path-traversal and unsafe members."""

    members = tar.getmembers()
    if len(members) > MAX_TAR_MEMBERS:
        raise ScanError("repoTooLarge", "Repo icindeki dosya sayisi izin verilen sinirin uzerinde.")

    destination_resolved = destination.resolve()
    for member in members:
        if member.issym() or member.islnk() or member.isdev():
            continue  # skip symlinks/hardlinks/device files entirely
        if not (member.isfile() or member.isdir()):
            continue

        member_path = (destination_resolved / member.name).resolve()
        if member_path != destination_resolved and destination_resolved not in member_path.parents:
            raise ValueError(f"Guvensiz arsiv yolu tespit edildi: {member.name}")

    safe_members = [
        member
        for member in members
        if (member.isfile() or member.isdir()) and not (member.issym() or member.islnk() or member.isdev())
    ]
    try:
        tar.extractall(destination, members=safe_members, filter="data")
    except TypeError:
        # Python < 3.12 does not support the `filter` argument; the manual
        # member filtering above already excludes symlinks/traversal.
        tar.extractall(destination, members=safe_members)


async def _tarball_url(client: httpx.AsyncClient, owner: str, repo: str, ref: str, authenticated: bool) -> str:
    """Where the source archive actually lives.

    Anonymous scans read codeload directly. Authenticated ones go through the
    API endpoint, which answers with a redirect to a *pre-signed* codeload URL —
    and that URL must then be fetched without the token attached, because
    presenting two credentials to a signed URL is how these downloads fail.
    """

    if not authenticated:
        return f"{CODELOAD}/{owner}/{repo}/tar.gz/{ref}"

    located = await client.get(
        f"{GITHUB_API}/repos/{owner}/{repo}/tarball/{ref}", follow_redirects=False
    )
    if located.status_code == 404:
        raise ScanError("repoPrivate", f"Repo veya branch/tag bulunamadi: {owner}/{repo}@{ref}")
    if located.status_code in {403, 429}:
        raise ScanError(
            "githubRateLimit",
            "GitHub kota sinirina takildik. Lutfen daha sonra tekrar deneyin.",
        )

    redirect = located.headers.get("location")
    if located.is_redirect and redirect:
        return redirect

    located.raise_for_status()
    raise ValueError("GitHub arsiv adresi alinamadi.")


async def _download_tarball(
    client: httpx.AsyncClient,
    owner: str,
    repo: str,
    ref: str,
    destination: Path,
    authenticated: bool = False,
) -> None:
    url = await _tarball_url(client, owner, repo, ref, authenticated)
    downloaded = 0
    tmp_archive = destination / "_source.tar.gz"

    # The signed URL carries its own authorisation; a fresh client guarantees the
    # session's Authorization header is not sent along with it.
    last_error: Exception | None = None
    async with httpx.AsyncClient(
        timeout=httpx.Timeout(90.0, connect=8.0),
        headers={"User-Agent": USER_AGENT},
        follow_redirects=True,
    ) as downloader:
        for attempt in range(3):
            downloaded = 0
            try:
                async with downloader.stream("GET", url) as response:
                    if response.status_code in {403, 429} and attempt < 2:
                        raw = (response.headers.get("Retry-After") or "").strip()
                        retry_after = float(raw) if raw.isdigit() else 1.5 * (attempt + 1)
                        await asyncio.sleep(min(retry_after, 8.0))
                        continue
                    _raise_for_github(
                        response,
                        missing=f"Repo veya branch/tag bulunamadi: {owner}/{repo}@{ref}",
                    )
                    with tmp_archive.open("wb") as handle:
                        async for chunk in response.aiter_bytes():
                            downloaded += len(chunk)
                            if downloaded > MAX_DOWNLOAD_BYTES:
                                raise ScanError("repoTooLarge", "Repo indirme boyutu izin verilen sinirin uzerinde.")
                            handle.write(chunk)
                last_error = None
                break
            except httpx.TimeoutException as exc:
                last_error = ScanError("scanTimeout", "GitHub indirmesi zaman asimina ugradi.")
                last_error.__cause__ = exc
                if attempt == 2:
                    raise last_error from exc
                await asyncio.sleep(1.5 * (attempt + 1))
        if last_error:
            raise last_error

    extract_dir = destination / "extracted"
    extract_dir.mkdir(exist_ok=True)
    with tarfile.open(tmp_archive, mode="r:gz") as tar:
        _safe_extract(tar, extract_dir)
    tmp_archive.unlink(missing_ok=True)


# Feeds the token to git over the environment. Putting it in the clone URL
# would publish it to every process listing on the machine; a credential helper
# that reads an env var keeps it out of `argv` entirely.
_TOKEN_CREDENTIAL_HELPER = (
    "!f() { echo username=x-access-token; echo password=$REPOVERSE_GH_TOKEN; }; f"
)


def _history_clone_command(owner: str, repo: str, ref: str, destination: Path, authenticated: bool) -> list[str]:
    credentials = ["-c", f"credential.helper={_TOKEN_CREDENTIAL_HELPER}"] if authenticated else []
    return [
        "git",
        *credentials,
        "clone",
        # No file contents...
        "--filter=blob:none",
        # ...and no working tree, so nothing ever asks for them. This is the
        # difference between 3.7s and 16.2s on a repository like fastapi.
        "--no-checkout",
        "--single-branch",
        # `git log` reads at most MAX_COMMITS anyway; fetching a deeper graph
        # would be paid for and thrown away.
        f"--depth={MAX_COMMITS}",
        f"--branch={ref}",
        f"https://github.com/{owner}/{repo}.git",
        str(destination),
    ]


async def _clone_history(
    owner: str, repo: str, ref: str, destination: Path, token: str | None = None
) -> Path | None:
    """Fetch a repository's commit graph — no file contents, no working tree.

    Runs as a cancellable subprocess rather than a blocking one: when the parse
    has finished and the graph still has not arrived, the caller drops it, and
    dropping it has to actually kill the `git` process rather than leave it
    running against a temporary directory that is about to be deleted.

    Returns None on any failure. History is a bonus, never a reason to fail a
    scan or to keep someone waiting.
    """

    if not shutil.which("git") or not _SAFE_REF_RE.match(ref):
        return None

    environment = {
        **os.environ,
        # Without these a repository that has gone private hangs the worker on a
        # credential prompt instead of failing.
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_ASKPASS": "",
        "GCM_INTERACTIVE": "never",
        **({"REPOVERSE_GH_TOKEN": token} if token else {}),
    }

    process: asyncio.subprocess.Process | None = None
    try:
        process = await asyncio.create_subprocess_exec(
            *_history_clone_command(owner, repo, ref, destination, bool(token)),
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
            env=environment,
        )
        await asyncio.wait_for(process.wait(), HISTORY_CLONE_TIMEOUT_SECONDS)
    except asyncio.CancelledError:
        await _abandon(process, destination)
        raise
    except (asyncio.TimeoutError, OSError, ValueError):
        await _abandon(process, destination)
        return None

    if process.returncode != 0 or not (destination / ".git").exists():
        shutil.rmtree(destination, ignore_errors=True)
        return None

    return destination


async def _abandon(process: asyncio.subprocess.Process | None, destination: Path) -> None:
    """Kill a running clone and remove whatever it managed to write."""

    if process is not None and process.returncode is None:
        with contextlib.suppress(ProcessLookupError):
            process.kill()
        with contextlib.suppress(Exception):
            await process.wait()
    shutil.rmtree(destination, ignore_errors=True)


async def _collect_history(task: "asyncio.Task[Path | None]", nodes: list[dict]) -> dict:
    """Attach the commit graph to `nodes`, if it arrived in time."""

    try:
        history_root = await asyncio.wait_for(task, HISTORY_GRACE_SECONDS)
    except (asyncio.TimeoutError, asyncio.CancelledError):
        return {"available": False, "reason": "timeout"}

    if history_root is None:
        return {"available": False}

    return await asyncio.to_thread(enrich_nodes, nodes, history_root)


_TARBALL_SHA_RE = re.compile(r"-([0-9a-f]{7,40})$")


def _commit_from_root(repo_root: Path) -> str | None:
    """The commit the tarball was cut from, read off its `{owner}-{repo}-{sha}/` directory.

    A branch name moves; the security review reads files back from GitHub
    later, and has to read the same commit that was scanned or its line
    numbers point at somebody else's code.
    """

    match = _TARBALL_SHA_RE.search(repo_root.name)
    return match.group(1) if match else None


def _find_repo_root(extract_dir: Path) -> Path:
    """GitHub tarballs contain a single top-level `{repo}-{sha}/` directory."""

    entries = [entry for entry in extract_dir.iterdir() if entry.is_dir()]
    if len(entries) == 1:
        return entries[0]
    return extract_dir


def _noop_progress(_stage: str) -> None:
    return None


async def scan_github_repository(url: str, on_progress=_noop_progress, token: str | None = None) -> dict:
    """Download a GitHub repository and scan it with `scan_repository`.

    `on_progress` receives a coarse stage name so a caller running this as a
    background job can report what is actually happening rather than guessing
    from elapsed time.

    `token` is a user's own OAuth token, supplied only for private
    repositories. When absent the scan is anonymous and can only ever reach
    public code — which is the case for every guest visitor.
    """

    owner, repo, requested_ref = _parse_repo_reference(url)

    headers = {"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"}
    # A user's own token takes precedence: it is the only thing that can see
    # their private repositories. The service token, when set, exists purely to
    # raise the anonymous API rate limit.
    auth_token = (token or "").strip() or os.getenv("GITHUB_TOKEN", "").strip()
    if auth_token:
        headers["Authorization"] = f"Bearer {auth_token}"

    async with httpx.AsyncClient(
        timeout=httpx.Timeout(20.0, connect=5.0),
        headers=headers,
        follow_redirects=True,
    ) as client:
        on_progress("metadata")
        # Re-bound: a rejected token is dropped here, and everything below
        # this line — the tarball download and the history clone — has to go
        # on without it rather than presenting it again.
        metadata, auth_token = await _fetch_metadata_anonymous_on_401(
            client, owner, repo, token=auth_token or None
        )

        size_kb = metadata.get("size", 0)
        if size_kb > MAX_REPO_KB:
            raise ScanError(
                "repoTooLarge",
                f"Repo boyutu ({size_kb} KB) izin verilen sinirin ({MAX_REPO_KB} KB) uzerinde.",
            )

        ref = requested_ref or metadata.get("default_branch") or "main"

        with tempfile.TemporaryDirectory(prefix="repoverse-github-") as tmp:
            tmp_path = Path(tmp)
            on_progress("downloading")

            # Started first so it runs during the download it must never delay.
            history_task = asyncio.create_task(
                _clone_history(owner, repo, ref, tmp_path / "history", token=auth_token or None)
            )

            try:
                await _download_tarball(client, owner, repo, ref, tmp_path, authenticated=bool(auth_token))
                repo_root = _find_repo_root(tmp_path / "extracted")
                commit = _commit_from_root(repo_root)

                on_progress("parsing")
                # Parsing is CPU-bound; off the event loop so concurrent scans
                # and job polling keep being served.
                result = await asyncio.to_thread(scan_repository, repo_root)
            except BaseException:
                history_task.cancel()
                with contextlib.suppress(BaseException):
                    await history_task
                raise

            # The tarball has no `.git`, so the parser's own history pass found
            # nothing; the commit graph arrives from the parallel clone instead.
            history_meta = await _collect_history(history_task, result["nodes"])

    display_root = f"github.com/{owner}/{repo}@{ref}"
    result["root"] = display_root
    result["mode"] = "github"
    result["meta"] = _build_meta(result.get("meta"), history_meta, owner, repo, ref, metadata)
    if commit:
        result["meta"]["commit"] = commit
    return result


def _build_meta(
    scanned_meta: dict | None,
    history_meta: dict | None,
    owner: str,
    repo: str,
    ref: str,
    metadata: dict,
) -> dict:
    """Combine what the scan found with what GitHub knows.

    Kept separate and explicit because the obvious version — assigning a
    fresh dict over ``result["meta"]`` — silently discards everything
    ``scan_repository`` put there. That is exactly how the declared
    dependencies came to be missing from every GitHub scan while local
    scans had them all along.
    """

    scanned = scanned_meta or {}

    return {
        **scanned,
        "history": history_meta,
        "owner": owner,
        "repo": repo,
        "ref": ref,
        "description": metadata.get("description") or "",
        "stars": metadata.get("stargazers_count", 0),
        "language": metadata.get("language") or "",
        "license": (metadata.get("license") or {}).get("spdx_id") if metadata.get("license") else None,
        "default_branch": metadata.get("default_branch"),
        # Whether GitHub considers this repository private. The caller uses it
        # to decide whether the scan may be shared through the public cache: a
        # public repository scanned by a signed-in user is still public data,
        # and keeping it in a per-account namespace would make everyone
        # re-scan the same well-known projects forever.
        "private": bool(metadata.get("private", False)),
    }

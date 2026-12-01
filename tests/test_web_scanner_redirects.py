"""Tests that the crawler re-validates every hop of a redirect chain."""

from __future__ import annotations

import httpx
import pytest

try:
    from repoverse_engine import web_scanner
except ImportError:  # pragma: no cover - fallback when run from the package directory
    import web_scanner


@pytest.mark.asyncio
async def test_safe_get_blocks_redirect_to_internal_target(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "evil.example.com":
            return httpx.Response(302, headers={"location": "http://169.254.169.254/latest/meta-data/"})
        raise AssertionError("Should never reach the redirect target")

    # Route the attacker-controlled hostname to an IP outside the blocklist
    # so only the redirect Location header is under test.
    monkeypatch.setattr(
        web_scanner,
        "assert_public_url",
        lambda url: None if "evil.example.com" in url else _real_assert(url),
    )

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport, follow_redirects=False) as client:
        with pytest.raises(ValueError):
            await web_scanner._safe_get(client, "http://evil.example.com/start")


def _real_assert(url: str) -> None:
    try:
        from repoverse_engine.security import assert_public_url as real
    except ImportError:  # pragma: no cover
        from security import assert_public_url as real
    real(url)


@pytest.mark.asyncio
async def test_safe_get_follows_safe_redirect_chain(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "safe.example.com" and request.url.path == "/start":
            return httpx.Response(302, headers={"location": "http://safe.example.com/final"})
        if request.url.host == "safe.example.com" and request.url.path == "/final":
            return httpx.Response(200, text="<html><title>ok</title></html>")
        raise AssertionError(f"Unexpected request: {request.url}")

    monkeypatch.setattr(web_scanner, "assert_public_url", lambda url: None)

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport, follow_redirects=False) as client:
        response = await web_scanner._safe_get(client, "http://safe.example.com/start")
    assert response.status_code == 200


@pytest.mark.asyncio
async def test_safe_get_raises_on_too_many_redirects(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"location": "http://safe.example.com/loop"})

    monkeypatch.setattr(web_scanner, "assert_public_url", lambda url: None)

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport, follow_redirects=False) as client:
        with pytest.raises(ValueError):
            await web_scanner._safe_get(client, "http://safe.example.com/loop")

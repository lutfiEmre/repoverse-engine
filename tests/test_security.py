"""Tests for the SSRF-safe URL guard. It always enforces in this engine."""

from __future__ import annotations

import pytest

from repoverse_engine.security import assert_public_url


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1:8000/internal",
        "http://169.254.169.254/latest/meta-data/",  # cloud metadata
        "http://10.0.0.1/",
        "http://172.16.0.5/",
        "http://192.168.1.1/",
        "http://[::1]/",
    ],
)
def test_blocks_internal_targets(url):
    with pytest.raises(ValueError):
        assert_public_url(url)


def test_allows_public_ip_literal():
    # A public documentation address (TEST-NET is reserved, so use a real public one).
    assert_public_url("http://93.184.216.34/")


def test_rejects_bad_scheme():
    with pytest.raises(ValueError):
        assert_public_url("ftp://93.184.216.34/")


def test_rejects_nonstandard_port():
    with pytest.raises(ValueError):
        assert_public_url("http://93.184.216.34:8080/")


def test_rejects_url_without_hostname():
    with pytest.raises(ValueError):
        assert_public_url("http:///nohost")

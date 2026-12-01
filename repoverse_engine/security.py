"""SSRF-safe URL validation for the website scanner.

Whoever asks for a website scan chooses the URL, so the scanner makes a
server-side request to an address a stranger points at — the textbook setup
for SSRF. `assert_public_url` refuses anything that is not on the public
internet: loopback, private, link-local (cloud metadata lives at
169.254.169.254), reserved, multicast and unspecified addresses, for both
IPv4 and IPv6, plus non-http(s) schemes and non-standard ports. The website
scanner re-checks it at every redirect hop.

Unlike the hosted RepoVerse deployment, this open-source engine enforces the
check unconditionally: there is no "trusted operator" bypass.
"""

from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlparse

BLOCKED_HOSTNAMES = {
    "metadata.google.internal",
    "metadata.goog",
}

ALLOWED_SCHEMES = {"http", "https"}
ALLOWED_PORTS = {None, 80, 443}


def _is_blocked_ip(ip_text: str) -> bool:
    address = ipaddress.ip_address(ip_text)
    return (
        address.is_private
        or address.is_loopback
        or address.is_link_local
        or address.is_reserved
        or address.is_multicast
        or address.is_unspecified
    )


def assert_public_url(url: str) -> None:
    """Raise ``ValueError`` if ``url`` is not safe for the server to fetch."""

    parsed = urlparse(url)
    if parsed.scheme not in ALLOWED_SCHEMES:
        raise ValueError(f"Unsupported URL scheme: {parsed.scheme or 'none'}")

    hostname = parsed.hostname
    if not hostname:
        raise ValueError("URL has no hostname.")

    if hostname.lower() in BLOCKED_HOSTNAMES:
        raise ValueError(f"Access to this hostname is blocked: {hostname}")

    port = parsed.port
    if port not in ALLOWED_PORTS:
        raise ValueError(f"Unsupported port: {port}")

    try:
        resolved = socket.getaddrinfo(hostname, None)
    except socket.gaierror as exc:
        raise ValueError(f"Hostname could not be resolved: {hostname}") from exc

    if not resolved:
        raise ValueError(f"Hostname could not be resolved: {hostname}")

    for _family, _type, _proto, _canonname, sockaddr in resolved:
        ip_text = sockaddr[0]
        try:
            if _is_blocked_ip(ip_text):
                raise ValueError(f"Access to this address is blocked: {ip_text}")
        except ValueError:
            raise
        except Exception as exc:  # pragma: no cover - defensive
            raise ValueError(f"Address could not be validated: {ip_text}") from exc

# Contributing to RepoVerse Engine

Thanks for your interest. This is the open-source core of RepoVerse; ideas and
fixes for the parsers, dependency graph, git-history enrichment and scanners are
welcome.

## Setup

```bash
pip install -e ".[dev]"
python -m pytest tests -q
```

Python 3.11+.

## Before a pull request

- `python -m pytest tests -q` passes.
- New behaviour comes with a test. The suite tests pure logic — no network
  services, no secrets.
- Match the surrounding style; comments explain *why*, not *what*.
- Keep it **local-first and passive**: analysis runs against a local folder or a
  public URL, needs no account or database, and the website scanner never sends
  anything beyond the `GET` requests a browser would make. Do not add probing,
  fuzzing, or anything that tries to bypass a site's protections.

## Scope

This package is the engine only. Accounts, billing, cloud storage and the 3D
rendering live in the hosted RepoVerse app and are out of scope here.

For security issues, see [SECURITY.md](SECURITY.md) — report privately.

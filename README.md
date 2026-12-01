# RepoVerse Engine

[![CI](https://github.com/lutfiEmre/repoverse-engine/actions/workflows/ci.yml/badge.svg)](https://github.com/lutfiEmre/repoverse-engine/actions/workflows/ci.yml) [![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE) [![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/)

Map a codebase into a dependency graph — offline, with no account, database or
upload. This is the open-source core of **[RepoVerse](https://repoverse.online)**,
the engine that turns a repository into files, symbols and import edges before
RepoVerse draws it as a 3D city.

- **Parse** Python, JavaScript and TypeScript into functions, classes and
  imports, using the standard-library AST for Python and a resolver for JS/TS
  (including the common `@/*` alias).
- **Resolve** a dependency graph: which file imports which, within the project.
- **Read declared dependencies** from `package.json`, `pyproject.toml` /
  `requirements.txt`, `go.mod` and `Cargo.toml`.
- **Enrich with git history**: per-file churn, authorship and recency.
- **Scan a public GitHub repo** by `owner/name`, anonymously or with a token.
- **Map a website** passively: same-origin pages, assets and technology
  fingerprints — only what a visitor's browser already loads, never attack
  traffic.

Everything runs on your machine, against a local folder or a public URL.

## Install

```bash
pip install repoverse-engine        # from PyPI (once published)
# or, from source:
git clone https://github.com/lutfiEmre/repoverse-engine
cd repoverse-engine
pip install -e .
```

Python 3.11+.

## Use it from the command line

```bash
# Dependency graph of a local repository, as JSON
python -m repoverse_engine ./my-project

# Declared external dependencies
python -m repoverse_engine ./my-project --deps

# Graph enriched with git history
python -m repoverse_engine ./my-project --history

# Passive map of a public website
python -m repoverse_engine --website https://example.com
```

## Use it as a library

```python
from repoverse_engine import scan_repository, read_dependencies, scan_website

graph = scan_repository("./my-project")
print(len(graph["nodes"]), "files,", len(graph["edges"]), "edges")

deps = read_dependencies("./my-project")

import asyncio
site = asyncio.run(scan_website("https://example.com"))
```

The graph is a plain `dict` of `nodes` and `edges` — easy to feed into your own
visualization, metrics or tooling.

## Safety

The website scanner is **passive and SSRF-safe**. Every request, including every
redirect hop, is restricted to public internet addresses: loopback, private,
link-local (cloud metadata), reserved and documentation ranges are refused, for
both IPv4 and IPv6. It sends only `GET` requests for resources a browser would
load. Please only scan sites you own or are authorised to test.

See [SECURITY.md](SECURITY.md) to report a vulnerability.

## Where this fits

RepoVerse Engine is the open part of an [Open Core](https://repoverse.online)
project: the hosted RepoVerse app adds the 3D rendering, accounts and cloud
features on top of this engine. This repository is self-contained and useful on
its own — a dependency-graph and repository-analysis library you can build with.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). In short: `pip install -e ".[dev]"`, then
`python -m pytest tests -q`. New behaviour comes with a test.

## License

MIT — see [LICENSE](LICENSE).

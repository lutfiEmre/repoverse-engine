"""Command-line entry point.

    python -m repoverse_engine <path>            # dependency graph as JSON
    python -m repoverse_engine <path> --deps     # declared dependencies
    python -m repoverse_engine <path> --history  # graph enriched with git history
    python -m repoverse_engine --website <url>   # passive public website map

Everything runs locally against a folder on disk (or a public URL). Nothing is
uploaded, and no credentials are needed.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys

from . import collect_history, enrich_nodes, read_dependencies, scan_repository, scan_website


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="repoverse-engine", description="Map a codebase into a dependency graph, offline.")
    parser.add_argument("path", nargs="?", help="Path to a local repository.")
    parser.add_argument("--deps", action="store_true", help="Print declared external dependencies instead of the graph.")
    parser.add_argument("--history", action="store_true", help="Enrich the graph with per-file git history.")
    parser.add_argument("--website", metavar="URL", help="Passively map a public website instead of a local repo.")
    parser.add_argument("--max-pages", type=int, default=8, help="Pages to crawl in website mode (default: 8).")
    args = parser.parse_args(argv)

    if args.website:
        result = asyncio.run(scan_website(args.website, max_pages=args.max_pages))
        json.dump(result, sys.stdout, indent=2, ensure_ascii=False)
        print()
        return 0

    if not args.path:
        parser.error("a repository path is required unless --website is given")

    if args.deps:
        json.dump(read_dependencies(args.path), sys.stdout, indent=2, ensure_ascii=False)
        print()
        return 0

    graph = scan_repository(args.path)
    if args.history:
        graph["nodes"] = enrich_nodes(graph.get("nodes", []), args.path).get("nodes", graph.get("nodes", []))
    json.dump(graph, sys.stdout, indent=2, ensure_ascii=False)
    print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

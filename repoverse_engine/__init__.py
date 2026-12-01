"""RepoVerse Engine — turn a codebase into a dependency graph, offline.

The open-source core of RepoVerse (https://repoverse.online): parse a local
repository or a public GitHub repo into files, symbols and import edges; read
declared dependencies; enrich with git history; and passively map a website's
public structure. No account, database or network service required.
"""

from .parser import scan_repository
from .dependencies import read_dependencies
from .git_history import collect_history, enrich_nodes
from .web_scanner import scan_website
from .security import assert_public_url

__all__ = [
    "scan_repository",
    "read_dependencies",
    "collect_history",
    "enrich_nodes",
    "scan_website",
    "assert_public_url",
]

__version__ = "0.1.0"

"""Language definitions for the repository parser.

Python keeps its own AST-based path in `parser.py` because it is exact; every
other language is described declaratively here. Regexes are deliberately
conservative — a missed function is invisible, but a false match distorts the
building it belongs to, so patterns anchor on real declaration syntax rather
than trying to be clever.

Import resolution differs by language family:

  relative  — the import names a file path (C/C++ includes, Ruby, PHP require)
  dotted    — a package path maps onto directories (Java, Kotlin)
  rust      — `mod`/`use` map onto sibling files or `mod.rs`
  js        — Node/TS resolution, handled in `parser.py`
  python    — handled in `parser.py`
  none      — the import names a package, not a file (Go, C# namespaces)

`none` is a deliberate choice: a wrong edge is worse than a missing one. Those
languages still get their files as buildings, and the city's streets come from
the folder tree rather than from imports, so the layout is unaffected.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field


@dataclass(frozen=True)
class LanguageSpec:
    """How to read one language."""

    # Node "type" — also the key the frontend colours by.
    name: str
    extensions: tuple[str, ...]
    function_patterns: tuple[re.Pattern[str], ...] = ()
    class_patterns: tuple[re.Pattern[str], ...] = ()
    import_patterns: tuple[re.Pattern[str], ...] = ()
    resolver: str = "none"
    # Extensions tried when an import resolves to a file without one.
    resolve_extensions: tuple[str, ...] = ()


def _c(pattern: str, flags: int = 0) -> re.Pattern[str]:
    return re.compile(pattern, flags)


M = re.MULTILINE

LANGUAGES: tuple[LanguageSpec, ...] = (
    # --- handled by dedicated code paths in parser.py -----------------------
    LanguageSpec(name="python", extensions=(".py", ".pyi"), resolver="python"),
    LanguageSpec(
        name="typescript",
        extensions=(".ts", ".mts", ".cts"),
        resolver="js",
        resolve_extensions=(".ts", ".tsx", ".js", ".jsx"),
    ),
    LanguageSpec(
        name="tsx",
        extensions=(".tsx",),
        resolver="js",
        resolve_extensions=(".ts", ".tsx", ".js", ".jsx"),
    ),
    LanguageSpec(
        name="javascript",
        extensions=(".js", ".jsx", ".mjs", ".cjs", ".vue", ".svelte"),
        resolver="js",
        resolve_extensions=(".js", ".jsx", ".ts", ".tsx"),
    ),
    # --- regex-driven languages --------------------------------------------
    LanguageSpec(
        name="go",
        extensions=(".go",),
        # Optional receiver group keeps methods as well as plain functions.
        function_patterns=(_c(r"^func\s+(?:\([^)]*\)\s*)?([A-Za-z_]\w*)\s*\(", M),),
        class_patterns=(_c(r"^type\s+([A-Za-z_]\w*)\s+(?:struct|interface)\b", M),),
        # Matches both `import "x"` and the quoted lines inside `import ( … )`.
        import_patterns=(_c(r'^\s*(?:import\s+)?(?:[\w.]+\s+)?"([^"]+)"\s*$', M),),
        resolver="none",
    ),
    LanguageSpec(
        name="rust",
        extensions=(".rs",),
        function_patterns=(_c(r"\bfn\s+([A-Za-z_]\w*)"),),
        class_patterns=(_c(r"\b(?:struct|enum|trait)\s+([A-Za-z_]\w*)"),),
        import_patterns=(
            _c(r"^\s*(?:pub\s+)?mod\s+([A-Za-z_]\w*)\s*;", M),
            _c(r"^\s*(?:pub\s+)?use\s+((?:crate|super|self)(?:::[A-Za-z_]\w*)+)", M),
        ),
        resolver="rust",
        resolve_extensions=(".rs",),
    ),
    LanguageSpec(
        name="java",
        extensions=(".java",),
        function_patterns=(
            _c(
                r"^[ \t]*(?:public|protected|private|static|final|abstract|synchronized|native|\s)+"
                r"[\w<>\[\],.?\s]+\s+([A-Za-z_]\w*)\s*\([^;{]*\)\s*(?:throws[\w,.\s]+)?\{",
                M,
            ),
        ),
        class_patterns=(_c(r"\b(?:class|interface|enum|record)\s+([A-Za-z_]\w*)"),),
        import_patterns=(_c(r"^\s*import\s+(?:static\s+)?([\w.]+)\s*;", M),),
        resolver="dotted",
        resolve_extensions=(".java",),
    ),
    LanguageSpec(
        name="kotlin",
        extensions=(".kt", ".kts"),
        function_patterns=(_c(r"\bfun\s+(?:<[^>]+>\s*)?(?:[\w.]+\.)?([A-Za-z_]\w*)\s*\("),),
        class_patterns=(_c(r"\b(?:class|object|interface)\s+([A-Za-z_]\w*)"),),
        import_patterns=(_c(r"^\s*import\s+([\w.]+)", M),),
        resolver="dotted",
        resolve_extensions=(".kt",),
    ),
    LanguageSpec(
        name="csharp",
        extensions=(".cs",),
        function_patterns=(
            _c(
                r"^[ \t]*(?:public|private|protected|internal|static|virtual|override|async|sealed|\s)+"
                r"[\w<>\[\],.?\s]+\s+([A-Za-z_]\w*)\s*\([^;{]*\)\s*\{",
                M,
            ),
        ),
        class_patterns=(_c(r"\b(?:class|struct|interface|record|enum)\s+([A-Za-z_]\w*)"),),
        # `using` names a namespace, not a file — nodes only, no edges.
        import_patterns=(_c(r"^\s*using\s+(?:static\s+)?([\w.]+)\s*;", M),),
        resolver="none",
    ),
    LanguageSpec(
        name="php",
        extensions=(".php",),
        function_patterns=(_c(r"\bfunction\s+&?\s*([A-Za-z_]\w*)\s*\("),),
        class_patterns=(_c(r"\b(?:class|interface|trait|enum)\s+([A-Za-z_]\w*)"),),
        import_patterns=(_c(r"\b(?:require|include)(?:_once)?\s*\(?\s*['\"]([^'\"]+)['\"]"),),
        resolver="relative",
        resolve_extensions=(".php",),
    ),
    LanguageSpec(
        name="ruby",
        extensions=(".rb", ".rake"),
        function_patterns=(_c(r"^\s*def\s+(?:self\.)?([A-Za-z_]\w*[?!=]?)", M),),
        class_patterns=(_c(r"^\s*(?:class|module)\s+([A-Z]\w*)", M),),
        import_patterns=(_c(r"\brequire_relative\s+['\"]([^'\"]+)['\"]"),),
        resolver="relative",
        resolve_extensions=(".rb",),
    ),
    LanguageSpec(
        name="cpp",
        extensions=(".c", ".h", ".cpp", ".hpp", ".cc", ".hh", ".cxx"),
        function_patterns=(
            _c(r"^[A-Za-z_][\w\s\*&:<>,]*?[\s\*&]([A-Za-z_]\w*)\s*\([^;)]*\)\s*(?:const\s*)?\{", M),
        ),
        class_patterns=(_c(r"\b(?:class|struct)\s+([A-Za-z_]\w*)\s*(?:final)?\s*[:{]"),),
        # Only quoted includes are project-local; <angle> ones are system headers.
        import_patterns=(_c(r'^\s*#\s*include\s+"([^"]+)"', M),),
        resolver="relative",
        resolve_extensions=(),
    ),
    LanguageSpec(
        name="swift",
        extensions=(".swift",),
        function_patterns=(_c(r"\bfunc\s+([A-Za-z_]\w*)"),),
        class_patterns=(_c(r"\b(?:class|struct|enum|protocol|actor)\s+([A-Za-z_]\w*)"),),
        import_patterns=(_c(r"^\s*import\s+([A-Za-z_]\w*)", M),),
        resolver="none",
    ),
)

# Later entries must not silently shadow earlier ones; `.tsx` deliberately
# appears in both the tsx and (historically) javascript families, so the first
# spec listed for an extension wins.
EXTENSION_MAP: dict[str, LanguageSpec] = {}
for _spec in LANGUAGES:
    for _extension in _spec.extensions:
        EXTENSION_MAP.setdefault(_extension, _spec)

SUPPORTED_EXTENSIONS: frozenset[str] = frozenset(EXTENSION_MAP)


def spec_for(extension: str) -> LanguageSpec | None:
    return EXTENSION_MAP.get(extension)


def _unique(items) -> list[str]:
    return list(dict.fromkeys(item for item in items if item))


def parse_with_spec(spec: LanguageSpec, source: str) -> tuple[list[str], list[str], list[str]]:
    """Runs a spec's patterns over a source file."""

    def collect(patterns: tuple[re.Pattern[str], ...]) -> list[str]:
        found: list[str] = []
        for pattern in patterns:
            for match in pattern.finditer(source):
                # Patterns may use several groups; take the first that matched.
                value = next((group for group in match.groups() if group), None)
                if value:
                    found.append(value)
        return _unique(found)

    return collect(spec.function_patterns), collect(spec.class_patterns), collect(spec.import_patterns)

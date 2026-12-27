"""ts_parse.py: loads the TypeScript and TSX grammars and parses source bytes.

The grammar package is imported on the first parse, so a repository without TypeScript never needs it.
Source files are only parsed, never run.

Public API
----------
parse(data, suffix) -> tree_sitter.Tree    raises ParserMissing or ParseFailed
require() -> None                          raises ParserMissing
SUFFIXES                                   the file endings that parse accepts
"""

from __future__ import annotations

from functools import lru_cache

from tree_sitter import Language, Parser, Tree

PACKAGE = "tree-sitter-typescript"
SUFFIXES = (".ts", ".tsx", ".mts", ".cts")


class ParserMissing(RuntimeError):
    """The grammar package is not installed. The message names it."""


class ParseFailed(ValueError):
    """The source has a syntax error, or syntax that this grammar does not know."""


@lru_cache(maxsize=2)
def _parser(tsx: bool) -> Parser:
    try:
        import tree_sitter_typescript as grammar
    except ImportError as exc:
        raise ParserMissing(
            f"TypeScript files need the Python package '{PACKAGE}', which is not installed. "
            f"Run `uv sync --frozen` in Kata's tools folder and try again."
        ) from exc
    return Parser(Language(grammar.language_tsx() if tsx else grammar.language_typescript()))


def require() -> None:
    """Raise ParserMissing when the grammar package is not installed."""
    _parser(False)


def parse(data: bytes, suffix: str) -> Tree:
    """Parse ``data`` with the TSX grammar for ``.tsx`` and the TypeScript grammar for the other suffixes.

    A tree with errors is never returned: a caller that overlooked them would report half a file as the whole.
    """
    suffix = suffix.lower()
    if suffix not in SUFFIXES:
        raise ValueError(f"not a TypeScript file ending: {suffix!r}")
    tree = _parser(suffix == ".tsx").parse(data)
    if tree.root_node.has_error:
        raise ParseFailed(f"cannot be parsed as TypeScript (near line {_error_line(tree)})")
    return tree


def _error_line(tree: Tree) -> int:
    """The 1-based line of the first error in the tree."""
    node = tree.root_node
    while not (node.is_error or node.is_missing):
        inner = next((child for child in node.children if child.has_error), None)
        if inner is None:
            break
        node = inner
    return node.start_point[0] + 1

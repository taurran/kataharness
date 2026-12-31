"""Tests for ts_parse.py: grammar choice, syntax errors and a missing parser package (A11.1, DESIGN L40)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

import ts_parse

TOOLS = Path(__file__).resolve().parent.parent
# `<T>value` is a type assertion in .ts and the start of an element in .tsx.
ASSERTION = b"const a = <string>value;\n"
ELEMENT = b"const a = <b>text</b>;\n"


@pytest.fixture
def without_parser(monkeypatch):
    """The state of a computer where the grammar package is not installed."""
    monkeypatch.setitem(sys.modules, "tree_sitter_typescript", None)
    ts_parse._parser.cache_clear()
    yield
    ts_parse._parser.cache_clear()


@pytest.mark.parametrize("suffix", [".ts", ".mts", ".cts", ".TS"])
def test_a11_1_typescript_grammar(suffix):
    assert ts_parse.parse(ASSERTION, suffix).root_node.type == "program"
    with pytest.raises(ts_parse.ParseFailed):
        ts_parse.parse(ELEMENT, suffix)


def test_a11_1_tsx_grammar():
    assert ts_parse.parse(ELEMENT, ".tsx").root_node.type == "program"
    with pytest.raises(ts_parse.ParseFailed):
        ts_parse.parse(ASSERTION, ".tsx")


def test_a11_1_error_names_the_line():
    with pytest.raises(ts_parse.ParseFailed, match="line 3"):
        ts_parse.parse(b"const a = 1;\nconst b = 2;\nfunction (\n", ".ts")


@pytest.mark.parametrize("suffix", [".js", ".py", "", "ts"])
def test_a11_1_other_endings_are_refused(suffix):
    with pytest.raises(ValueError, match="not a TypeScript file ending"):
        ts_parse.parse(b"", suffix)


def test_a11_1_empty_file_and_byte_order_mark():
    assert ts_parse.parse(b"", ".ts").root_node.child_count == 0
    assert ts_parse.parse("\ufeffconst a = 1;".encode(), ".ts").root_node.child_count == 1


def test_a11_1_missing_parser_is_named(without_parser):
    with pytest.raises(ts_parse.ParserMissing, match="tree-sitter-typescript"):
        ts_parse.parse(b"", ".ts")
    with pytest.raises(ts_parse.ParserMissing, match="tree-sitter-typescript"):
        ts_parse.require()


def test_a11_1_import_does_not_load_the_grammar():
    code = "import sys, ts_parse, ts_graph, graph_gen; sys.exit('tree_sitter_typescript' in sys.modules)"
    assert subprocess.run([sys.executable, "-B", "-c", code], cwd=TOOLS, timeout=60).returncode == 0

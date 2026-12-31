"""test_graph_gen.py — TDD for graph_gen.build_graph.

Tests run against in-memory fixture files written to tmp_path.
Schema required fields are validated per protocol/graph.md.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

# ---------------------------------------------------------------------------
# Fixture helpers
# ---------------------------------------------------------------------------

FIXTURE_A = """\
import fixture_b

def greet(name):
    return f"hello {name}"

class Greeter:
    def greet(self, name):
        return greet(name)
"""

# Same-name function defined twice — collision ordinal test
FIXTURE_B = """\
def process(data):
    return data

def process(data, extra):
    return (data, extra)
"""

# Extra file with import of fixture_a (for cross-file import edge)
FIXTURE_C = """\
from fixture_a import greet

def run():
    return greet("world")
"""


def write_fixtures(tmp_path: Path) -> tuple[Path, Path, Path]:
    """Write the three fixture .py files into tmp_path and return their paths."""
    a = tmp_path / "fixture_a.py"
    b = tmp_path / "fixture_b.py"
    c = tmp_path / "fixture_c.py"
    a.write_text(FIXTURE_A, encoding="utf-8")
    b.write_text(FIXTURE_B, encoding="utf-8")
    c.write_text(FIXTURE_C, encoding="utf-8")
    return a, b, c


# ---------------------------------------------------------------------------
# Schema validator (inline — mirrors protocol/graph.md required fields)
# ---------------------------------------------------------------------------

FILE_NODE_REQUIRED = {"id", "kind", "path", "hash", "rank"}
SYMBOL_NODE_REQUIRED = {"id", "kind", "path", "name", "symKind", "span", "rank"}
EDGE_REQUIRED = {"src", "dst", "kind", "weight"}
VALID_SYM_KINDS = {"function", "class", "method", "interface", "type", "constant", "other"}
VALID_EDGE_KINDS = {"def", "ref", "call", "import"}


def validate_graph(graph: dict) -> list[str]:
    """Return a list of schema violations; empty list == valid."""
    errors: list[str] = []
    nodes = graph.get("nodes", [])
    edges = graph.get("edges", [])
    meta = graph.get("meta", {})

    # meta
    for mf in ("backend", "repoHash", "generatedAt"):
        if mf not in meta:
            errors.append(f"meta missing field: {mf}")

    node_ids: set[str] = set()
    for i, node in enumerate(nodes):
        nid = node.get("id", f"<node[{i}] no id>")
        node_ids.add(nid)
        kind = node.get("kind")
        if kind == "file":
            for f in FILE_NODE_REQUIRED:
                if f not in node:
                    errors.append(f"file node {nid!r} missing required field: {f}")
            if not isinstance(node.get("rank"), (int, float)):
                errors.append(f"file node {nid!r} rank must be float")
        elif kind == "symbol":
            for f in SYMBOL_NODE_REQUIRED:
                if f not in node:
                    errors.append(f"symbol node {nid!r} missing required field: {f}")
            sym_kind = node.get("symKind")
            if sym_kind not in VALID_SYM_KINDS:
                errors.append(f"symbol node {nid!r} invalid symKind: {sym_kind!r}")
            span = node.get("span")
            if not (isinstance(span, list) and len(span) == 2):
                errors.append(f"symbol node {nid!r} span must be [start, end]")
            else:
                s, e = span
                if not (isinstance(s, int) and isinstance(e, int) and s >= 1 and e >= s):
                    errors.append(f"symbol node {nid!r} span {span} must be 1-indexed inclusive")
            if not isinstance(node.get("rank"), (int, float)):
                errors.append(f"symbol node {nid!r} rank must be float")
        else:
            errors.append(f"node {nid!r} has invalid kind: {kind!r}")

    for j, edge in enumerate(edges):
        for f in EDGE_REQUIRED:
            if f not in edge:
                errors.append(f"edge[{j}] missing required field: {f}")
        if edge.get("kind") not in VALID_EDGE_KINDS:
            errors.append(f"edge[{j}] invalid kind: {edge.get('kind')!r}")
        if not isinstance(edge.get("weight"), (int, float)):
            errors.append(f"edge[{j}] weight must be float")

    return errors


# ---------------------------------------------------------------------------
# Tests — written first (RED before implementation)
# ---------------------------------------------------------------------------


def test_import_available():
    """graph_gen module can be imported."""
    import graph_gen  # noqa: F401


def test_build_graph_returns_dict(tmp_path):
    """build_graph returns a dict with nodes/edges/meta keys."""
    write_fixtures(tmp_path)
    from graph_gen import build_graph

    g = build_graph(tmp_path)
    assert isinstance(g, dict)
    assert "nodes" in g
    assert "edges" in g
    assert "meta" in g


def test_file_nodes_exist(tmp_path):
    """A file node exists for each discovered .py file."""
    write_fixtures(tmp_path)
    from graph_gen import build_graph

    g = build_graph(tmp_path)
    file_nodes = {n["path"]: n for n in g["nodes"] if n["kind"] == "file"}
    paths = set(file_nodes.keys())
    # All three fixture files should appear (repo-relative, forward-slash)
    assert any("fixture_a" in p for p in paths), f"fixture_a missing from {paths}"
    assert any("fixture_b" in p for p in paths), f"fixture_b missing from {paths}"
    assert any("fixture_c" in p for p in paths), f"fixture_c missing from {paths}"


def test_file_nodes_have_required_fields(tmp_path):
    """File nodes carry id, kind, path, hash, rank."""
    write_fixtures(tmp_path)
    from graph_gen import build_graph

    g = build_graph(tmp_path)
    file_nodes = [n for n in g["nodes"] if n["kind"] == "file"]
    assert file_nodes, "no file nodes found"
    for n in file_nodes:
        for field in FILE_NODE_REQUIRED:
            assert field in n, f"file node {n.get('id')!r} missing {field!r}"
        assert isinstance(n["rank"], float), f"rank must be float in {n['id']!r}"
        assert n["hash"], f"hash must be non-empty in {n['id']!r}"


def test_function_symbol_node(tmp_path):
    """Top-level function_definition becomes a symbol node with symKind=function."""
    write_fixtures(tmp_path)
    from graph_gen import build_graph

    g = build_graph(tmp_path)
    sym_ids = {n["id"]: n for n in g["nodes"] if n["kind"] == "symbol"}

    # fixture_a.py has top-level function 'greet'
    greet_node = next(
        (n for n in sym_ids.values() if "fixture_a" in n["path"] and n["name"] == "greet"),
        None,
    )
    assert greet_node is not None, f"greet symbol not found; symbols: {list(sym_ids)}"
    assert greet_node["symKind"] == "function"
    # span is 1-indexed inclusive: greet is defined at line 3 in fixture_a
    start, end = greet_node["span"]
    assert start >= 1
    assert end >= start


def test_class_symbol_node(tmp_path):
    """Class definition becomes a symbol node with symKind=class."""
    write_fixtures(tmp_path)
    from graph_gen import build_graph

    g = build_graph(tmp_path)
    sym_nodes = [n for n in g["nodes"] if n["kind"] == "symbol"]
    class_nodes = [n for n in sym_nodes if n.get("symKind") == "class"]
    assert class_nodes, "no class symbol nodes found"
    names = [n["name"] for n in class_nodes]
    assert "Greeter" in names, f"Greeter class not found; class nodes: {names}"


def test_method_symbol_node(tmp_path):
    """Method inside a class becomes a symbol node with symKind=method."""
    write_fixtures(tmp_path)
    from graph_gen import build_graph

    g = build_graph(tmp_path)
    sym_nodes = [n for n in g["nodes"] if n["kind"] == "symbol"]
    method_nodes = [n for n in sym_nodes if n.get("symKind") == "method"]
    assert method_nodes, "no method symbol nodes found"
    names = [n["name"] for n in method_nodes]
    # fixture_a's Greeter.greet should be a method
    assert "greet" in names, f"greet method not found; method nodes: {names}"


def test_span_is_1indexed_inclusive(tmp_path):
    """Symbol span values are 1-indexed (start >= 1) and inclusive (end >= start)."""
    write_fixtures(tmp_path)
    from graph_gen import build_graph

    g = build_graph(tmp_path)
    sym_nodes = [n for n in g["nodes"] if n["kind"] == "symbol"]
    assert sym_nodes, "no symbol nodes found"
    for n in sym_nodes:
        span = n["span"]
        assert isinstance(span, list) and len(span) == 2, f"bad span in {n['id']!r}"
        s, e = span
        assert s >= 1, f"span start must be >= 1 in {n['id']!r}, got {s}"
        assert e >= s, f"span end must be >= start in {n['id']!r}, got span={span}"


def test_same_name_collision_ordinals(tmp_path):
    """Same-name function defined twice gets ids ::name and ::name~1."""
    write_fixtures(tmp_path)
    from graph_gen import build_graph

    g = build_graph(tmp_path)
    sym_nodes = [n for n in g["nodes"] if n["kind"] == "symbol"]
    b_syms = [n for n in sym_nodes if "fixture_b" in n["path"] and n["name"] == "process"]
    ids = {n["id"] for n in b_syms}
    assert len(b_syms) == 2, f"expected 2 'process' symbols in fixture_b, got {len(b_syms)}: {ids}"
    # One should have no suffix, one should have ~1
    suffixes = set()
    for n in b_syms:
        tail = n["id"].split("::")[-1]  # e.g. "process" or "process~1"
        suffixes.add(tail)
    assert "process" in suffixes, f"first collision should have no suffix; ids={ids}"
    assert "process~1" in suffixes, f"second collision should have ~1 suffix; ids={ids}"


def test_def_edges_file_to_symbol(tmp_path):
    """Every symbol has a 'def' edge from its file node."""
    write_fixtures(tmp_path)
    from graph_gen import build_graph

    g = build_graph(tmp_path)
    def_edges = {(e["src"], e["dst"]) for e in g["edges"] if e["kind"] == "def"}
    sym_nodes = [n for n in g["nodes"] if n["kind"] == "symbol"]
    assert sym_nodes, "no symbol nodes"
    for sym in sym_nodes:
        file_id = next(
            n["id"] for n in g["nodes"]
            if n["kind"] == "file" and n["path"] == sym["path"]
        )
        assert (file_id, sym["id"]) in def_edges, (
            f"missing def edge {file_id!r} -> {sym['id']!r}"
        )


def test_import_edge_file_to_file(tmp_path):
    """An import between two fixture files produces a file→file import edge."""
    write_fixtures(tmp_path)
    from graph_gen import build_graph

    g = build_graph(tmp_path)
    import_edges = [(e["src"], e["dst"]) for e in g["edges"] if e["kind"] == "import"]
    # fixture_a imports fixture_b; fixture_c imports fixture_a
    file_nodes = {n["path"]: n["id"] for n in g["nodes"] if n["kind"] == "file"}

    # At least one cross-file import edge must exist
    assert import_edges, f"no import edges found; edges: {[e['kind'] for e in g['edges']]}"

    # Check that the import edge endpoints are file node ids
    file_ids = set(file_nodes.values())
    for src, dst in import_edges:
        assert src in file_ids, f"import edge src {src!r} is not a file node id"
        assert dst in file_ids, f"import edge dst {dst!r} is not a file node id"


# ---------------------------------------------------------------------------
# F2 — src-layout import resolution
# ---------------------------------------------------------------------------

def _write_src_layout(tmp_path: Path) -> None:
    """A src-layout package: src/mypkg/{__init__,core,app}.py where app imports core."""
    pkg = tmp_path / "src" / "mypkg"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "core.py").write_text("def helper():\n    return 1\n", encoding="utf-8")
    (pkg / "app.py").write_text(
        "from mypkg.core import helper\n\ndef run():\n    return helper()\n",
        encoding="utf-8",
    )


def test_src_layout_import_edge_resolves(tmp_path):
    """F2: `from mypkg.core import helper` under a src/ layout resolves to
    src/mypkg/core.py (previously produced ZERO import edges → flat PageRank)."""
    _write_src_layout(tmp_path)
    from graph_gen import build_graph

    g = build_graph(tmp_path)
    import_edges = {(e["src"], e["dst"]) for e in g["edges"] if e["kind"] == "import"}
    assert ("src/mypkg/app.py", "src/mypkg/core.py") in import_edges, (
        f"src-layout import edge missing; import edges: {sorted(import_edges)}"
    )


def test_discover_source_roots_src_layout():
    from graph_gen import _discover_source_roots

    roots = _discover_source_roots({"src/mypkg/__init__.py", "src/mypkg/core.py"})
    assert roots == ["src"]


def test_discover_source_roots_flat_is_empty():
    """Flat layout (repo-root package or bare modules) yields no extra source
    root — repo-root packages are already covered by absolute candidates."""
    from graph_gen import _discover_source_roots

    assert _discover_source_roots({"pkg/__init__.py", "pkg/mod.py"}) == []
    assert _discover_source_roots({"fixture_a.py", "fixture_b.py"}) == []


def test_module_to_path_appends_src_candidates_last():
    """Flat-layout candidate order is preserved (src candidates appended last)."""
    from graph_gen import _module_to_path

    cands = _module_to_path("mypkg.core", "src/mypkg", source_roots=["src"])
    assert cands[:4] == [
        "src/mypkg/mypkg/core.py",
        "src/mypkg/mypkg/core/__init__.py",
        "mypkg/core.py",
        "mypkg/core/__init__.py",
    ]
    assert "src/mypkg/core.py" in cands[4:]


def test_no_phantom_edge_when_target_missing(tmp_path):
    """A module with no matching file produces no import edge (no false edges)."""
    from graph_gen import build_graph

    (tmp_path / "solo.py").write_text(
        "from nonexistent.module import thing\n\ndef f():\n    return 1\n",
        encoding="utf-8",
    )
    g = build_graph(tmp_path)
    import_edges = [e for e in g["edges"] if e["kind"] == "import"]
    assert import_edges == []


def test_meta_backend(tmp_path):
    """meta.backend == 'tree-sitter'."""
    write_fixtures(tmp_path)
    from graph_gen import build_graph

    g = build_graph(tmp_path)
    assert g["meta"]["backend"] == "tree-sitter"


def test_meta_required_fields(tmp_path):
    """meta has backend, repoHash, generatedAt."""
    write_fixtures(tmp_path)
    from graph_gen import build_graph

    g = build_graph(tmp_path)
    meta = g["meta"]
    assert "backend" in meta
    assert "repoHash" in meta
    assert "generatedAt" in meta
    assert meta["repoHash"], "repoHash must be non-empty"
    assert meta["generatedAt"], "generatedAt must be non-empty"


def test_full_schema_validation(tmp_path):
    """Full schema validator reports zero errors on graph output."""
    write_fixtures(tmp_path)
    from graph_gen import build_graph

    g = build_graph(tmp_path)
    errors = validate_graph(g)
    assert not errors, "Schema violations:\n" + "\n".join(errors)


def test_incremental_reuse(tmp_path):
    """Passing a previous graph reuses unchanged file nodes."""
    write_fixtures(tmp_path)
    from graph_gen import build_graph

    g1 = build_graph(tmp_path)
    # Build again with prev — must produce valid graph
    g2 = build_graph(tmp_path, prev=g1)
    errors = validate_graph(g2)
    assert not errors, "Schema violations on incremental build:\n" + "\n".join(errors)
    # Same node count (no file changed)
    assert len(g2["nodes"]) == len(g1["nodes"]), "incremental build changed node count despite no file changes"


def test_incremental_detects_change(tmp_path):
    """Incremental rebuild picks up a changed file."""
    write_fixtures(tmp_path)
    from graph_gen import build_graph

    g1 = build_graph(tmp_path)
    # Mutate fixture_b
    b = tmp_path / "fixture_b.py"
    b.write_text(FIXTURE_B + "\ndef new_func(): pass\n", encoding="utf-8")
    g2 = build_graph(tmp_path, prev=g1)
    errors = validate_graph(g2)
    assert not errors, "Schema violations after mutation:\n" + "\n".join(errors)
    # new_func should appear
    sym_ids = {n["id"] for n in g2["nodes"] if n["kind"] == "symbol"}
    assert any("new_func" in sid for sid in sym_ids), (
        f"new_func not found after incremental rebuild; symbols: {sym_ids}"
    )


# ---------------------------------------------------------------------------
# Path-traversal guard (CWE-23)
# ---------------------------------------------------------------------------


def test_safe_path_rejects_dotdot_traversal():
    """_safe_path must raise ValueError for any path containing '..'."""
    from graph_gen import _safe_path

    with pytest.raises(ValueError, match="refusing path with '\\.\\.'" ):
        _safe_path("../../etc/passwd")


def test_safe_path_rejects_dotdot_in_middle():
    """_safe_path must reject '..' even when embedded mid-path."""
    from graph_gen import _safe_path

    with pytest.raises(ValueError):
        _safe_path("valid/../../escape")


def test_safe_path_accepts_normal_path(tmp_path):
    """_safe_path must resolve a clean path without raising."""
    from pathlib import Path

    from graph_gen import _safe_path

    result = _safe_path(str(tmp_path / "sub" / "dir"))
    assert isinstance(result, Path)

def test_skips_venv_pycache(tmp_path):
    """build_graph skips .venv and __pycache__ directories."""
    write_fixtures(tmp_path)
    venv_dir = tmp_path / ".venv"
    venv_dir.mkdir()
    (venv_dir / "skip_me.py").write_text("def should_not_appear(): pass", encoding="utf-8")
    cache_dir = tmp_path / "__pycache__"
    cache_dir.mkdir()
    (cache_dir / "also_skip.py").write_text("def also_not(): pass", encoding="utf-8")

    from graph_gen import build_graph

    g = build_graph(tmp_path)
    paths = {n["path"] for n in g["nodes"]}
    assert not any(".venv" in p for p in paths), f".venv paths leaked into graph: {paths}"
    assert not any("__pycache__" in p for p in paths), f"__pycache__ paths leaked into graph: {paths}"


def test_cli_produces_valid_json(tmp_path):
    """CLI --root --out writes valid kata.graph.json."""
    write_fixtures(tmp_path)
    out = tmp_path / "out.json"
    result = subprocess.run(
        [sys.executable, "-m", "graph_gen", "--root", str(tmp_path), "--out", str(out)],
        capture_output=True,
        text=True,
        cwd=str(Path(__file__).parent.parent),  # tools/ dir
    )
    assert result.returncode == 0, f"CLI failed:\nstdout={result.stdout}\nstderr={result.stderr}"
    assert out.exists(), "CLI did not create output file"
    g = json.loads(out.read_text(encoding="utf-8"))
    errors = validate_graph(g)
    assert not errors, "CLI output schema violations:\n" + "\n".join(errors)


def test_no_call_edges(tmp_path):
    """call edges are oracle-only and must NOT appear in tree-sitter floor output."""
    write_fixtures(tmp_path)
    from graph_gen import build_graph

    g = build_graph(tmp_path)
    call_edges = [e for e in g["edges"] if e["kind"] == "call"]
    assert not call_edges, f"unexpected call edges (oracle-only): {call_edges}"


def test_pagerank_nonzero(tmp_path):
    """PageRank values are non-negative floats; at least one node has rank > 0."""
    write_fixtures(tmp_path)
    from graph_gen import build_graph

    g = build_graph(tmp_path)
    ranks = [n["rank"] for n in g["nodes"]]
    assert all(isinstance(r, float) for r in ranks), "not all ranks are float"
    assert any(r > 0 for r in ranks), "all ranks are 0 — PageRank not computed"


# --- Adval fold (2026-07-02): F2-1, F2-2, P0-F1 seam ------------------------------

def test_discover_source_roots_namespace_src_fallback():
    # F2-1 (L3 verbatim): a PEP-420 namespace src-layout (no __init__.py anywhere)
    # falls back to the literal `src/` root — else the repo gets ZERO import edges
    # (the exact flat-PageRank symptom F2 exists to fix).
    from graph_gen import _discover_source_roots
    roots = _discover_source_roots({"src/pkg/mod.py", "src/pkg/app.py", "README.md"})
    assert roots == ["src"]


def test_discover_source_roots_no_src_no_fallback():
    # The fallback must not fire on a repo without src/ (no phantom root).
    from graph_gen import _discover_source_roots
    assert _discover_source_roots({"app.py", "lib/util.py"}) == []


def test_discover_source_roots_excludes_test_dirs():
    # F2-2: a package under tests/ (tests/helpers/__init__.py with no
    # tests/__init__.py) must NOT promote `tests` to a source root — that
    # manufactures import edges that cannot resolve at runtime.
    from graph_gen import _discover_source_roots
    roots = _discover_source_roots(
        {"tests/helpers/__init__.py", "tests/helpers/db.py", "app.py"}
    )
    assert roots == []


# --- T-08 / BURN-C (2026-08-04): the src/ fallback was doubly blind ---------------
#
# The 2 July fallback fired ONLY when `roots` was empty AND ONLY for a literal
# TOP-LEVEL `src/`. Both halves of that guard drop real source roots on layouts
# that are common in the wild, and the symptom is silent: `_module_to_path` gets
# no source root, so EVERY import edge is dropped and PageRank goes flat — the
# exact failure F2 was built to fix, resurfacing one directory level down.

def test_discover_source_roots_nested_namespace_src():
    # Blindness 1 — NESTED PEP-420 src-layout (no __init__.py anywhere).
    # `startswith("src/")` is False for "backend/src/..." so the fallback misses
    # it and returns []. Note the __init__.py path ALREADY handles nesting
    # correctly (backend/src/pkg/__init__.py yields ["backend/src"]) — only the
    # namespace fallback is level-locked.
    from graph_gen import _discover_source_roots

    roots = _discover_source_roots(
        {"backend/src/pkg/mod.py", "backend/src/pkg/app.py", "README.md"}
    )
    assert roots == ["backend/src"]


def test_discover_source_roots_namespace_src_alongside_package():
    # Blindness 2 — the fallback is gated on `not roots`, so a single unrelated
    # __init__.py package ANYWHERE makes `roots` non-empty and the namespace
    # src/ root is never even considered. Both roots are real; both are needed.
    from graph_gen import _discover_source_roots

    roots = _discover_source_roots(
        {"src/ns/mod.py", "src/ns/app.py", "lib/pkg/__init__.py", "lib/pkg/m.py"}
    )
    assert roots == ["lib", "src"]


def test_discover_source_roots_src_root_is_sorted():
    # Determinism Doctrine law 2 — this list drives artifact content (candidate
    # order in _module_to_path), so it is sorted regardless of set iteration.
    from graph_gen import _discover_source_roots

    roots = _discover_source_roots(
        {"z/src/a/m.py", "a/src/b/m.py", "m/src/c/m.py", "README.md"}
    )
    assert roots == sorted(roots) == ["a/src", "m/src", "z/src"]


def test_discover_source_roots_ignores_src_under_non_source_dirs():
    # The widened fallback keeps the _NON_SOURCE_ROOTS guard: a src/ dir under
    # tests/ is not on sys.path, so promoting it would manufacture false edges.
    from graph_gen import _discover_source_roots

    assert _discover_source_roots({"tests/src/pkg/mod.py", "app.py"}) == []


def test_discover_source_roots_ignores_src_inside_a_package():
    # `pkg/src/...` where pkg IS a package is a SUBPACKAGE dir, not a source
    # root — importable as pkg.src.*, never as a top-level prefix.
    from graph_gen import _discover_source_roots

    assert _discover_source_roots({"pkg/__init__.py", "pkg/src/mod.py"}) == []


def test_discover_source_roots_src_needs_a_python_file():
    # No phantom root: a src/ dir holding no .py file is not a source root.
    from graph_gen import _discover_source_roots

    assert _discover_source_roots({"src/assets/logo.svg", "app.py"}) == []


def test_namespace_src_layout_import_edge_resolves(tmp_path):
    # End-to-end: namespace src-layout now produces the import edge via the
    # src/ fallback root.
    from graph_gen import _extract_imports
    paths = {"src/pkg/mod.py", "src/pkg/app.py"}
    edges = _extract_imports(b"from pkg.mod import h\n", "src/pkg/app.py", paths)
    assert ("src/pkg/app.py", "src/pkg/mod.py") in edges


def test_relative_import_edge_resolves(tmp_path):
    # P0-F1 seam: `from .provider import foo` resolves to the sibling file
    # (previously produced a `pkg//provider.py` candidate that never matched).
    from graph_gen import _extract_imports
    paths = {"pkg/__init__.py", "pkg/provider.py", "pkg/consumer.py"}
    edges = _extract_imports(b"from .provider import foo\n", "pkg/consumer.py", paths)
    assert ("pkg/consumer.py", "pkg/provider.py") in edges
    # two-dot parent-relative
    paths2 = {"a/__init__.py", "a/b/__init__.py", "a/b/mod.py", "a/other.py"}
    edges2 = _extract_imports(b"from ..other import x\n", "a/b/mod.py", paths2)
    assert ("a/b/mod.py", "a/other.py") in edges2


def test_submodule_import_edge_resolves(tmp_path):
    # P0-F1 seam: `from pkg import mod` / `from . import mod` bind a MODULE —
    # the module file is the true edge target, not just the package __init__.
    from graph_gen import _extract_imports
    paths = {"pkg/__init__.py", "pkg/mod.py", "user.py"}
    edges = _extract_imports(b"from pkg import mod\n", "user.py", paths)
    assert ("user.py", "pkg/mod.py") in edges
    edges2 = _extract_imports(b"from . import mod\n", "pkg/__init__.py", paths)
    assert ("pkg/__init__.py", "pkg/mod.py") in edges2


# ---------------------------------------------------------------------------
# Determinism (2026-07-12 health review, DET-01 / DETERMINISM-DOCTRINE laws 2-3)
# ---------------------------------------------------------------------------

def test_build_graph_deterministic_across_file_order(tmp_path):
    """Identical inputs => identical nodes/edges regardless of files= arg order.

    Discovery order must never leak into the artifact: node order, edge order,
    and (critically) ref-edge TARGET selection for multiply-defined symbol names
    must not depend on input/file-listing order. Mutation check: this test fails
    if the sorted() discovery/iteration in build_graph is removed.
    """
    from graph_gen import build_graph

    # Two files defining the SAME symbol name, plus a caller — ref-target
    # selection between the duplicates is the order-sensitive path.
    (tmp_path / "dup_a.py").write_text("def shared_helper():\n    return 1\n", encoding="utf-8")
    (tmp_path / "dup_b.py").write_text("def shared_helper():\n    return 2\n", encoding="utf-8")
    (tmp_path / "caller.py").write_text(
        "def use_it():\n    return shared_helper()\n", encoding="utf-8"
    )

    files = [tmp_path / "dup_a.py", tmp_path / "dup_b.py", tmp_path / "caller.py"]
    g_fwd = build_graph(tmp_path, files=files)
    g_rev = build_graph(tmp_path, files=list(reversed(files)))

    assert g_fwd["nodes"] == g_rev["nodes"], "node list must be input-order-independent"
    assert g_fwd["edges"] == g_rev["edges"], "edge list (incl. ref targets) must be input-order-independent"


def test_ref_edge_target_is_lexicographically_pinned(tmp_path):
    """With a multiply-defined symbol name, the best-effort ref edge picks the
    lexicographically-first out-of-file candidate — pinned so graph topology
    (and thus PageRank) cannot vary run-to-run."""
    from graph_gen import build_graph

    (tmp_path / "zz_late.py").write_text("def shared_helper():\n    return 1\n", encoding="utf-8")
    (tmp_path / "aa_early.py").write_text("def shared_helper():\n    return 2\n", encoding="utf-8")
    (tmp_path / "caller.py").write_text(
        "def use_it():\n    return shared_helper()\n", encoding="utf-8"
    )

    g = build_graph(tmp_path)
    ref_edges = [e for e in g["edges"] if e["kind"] == "ref"]
    ref_targets = {e["dst"] for e in ref_edges if e["src"].startswith("caller.py")}
    assert ref_targets, "expected a best-effort ref edge from caller.py"
    assert all(t.startswith("aa_early.py") for t in ref_targets), (
        f"ref target must be the lexicographically-first candidate; got {ref_targets}"
    )


# --- DET-14 fold (2026-07-12 health review): injectable generatedAt --------------

def test_build_graph_generated_at_injectable(tmp_path):
    """DET-14 (DETERMINISM-DOCTRINE law 7): generatedAt is an injectable clock — a
    pinned value must appear verbatim in meta so callers/tests get a byte-stable
    durable artifact instead of datetime.now() diff-noise on regeneration."""
    from graph_gen import build_graph
    pinned = "2020-01-01T00:00:00+00:00"
    g = build_graph(tmp_path, generated_at=pinned)
    assert g["meta"]["generatedAt"] == pinned


def test_build_graph_generated_at_defaults_to_now(tmp_path):
    """BC: an absent generated_at still stamps a real ISO time (field never dropped)."""
    from graph_gen import build_graph
    g = build_graph(tmp_path)
    assert isinstance(g["meta"]["generatedAt"], str) and g["meta"]["generatedAt"]


# --- TypeScript in the code map (A11.1, A11.2, DESIGN L40 and L41) --------------

TS_MAP = Path(__file__).parent / "fixtures" / "ts" / "map"
NEW_META = {"unmappedFiles", "unparsedFiles", "unresolvedImports"}


def _graph(root, **kwargs):
    from graph_gen import build_graph
    return build_graph(root, generated_at="2020-01-01T00:00:00+00:00", **kwargs)


def _edges(graph, kind):
    return {(e["src"], e["dst"]) for e in graph["edges"] if e["kind"] == kind}


def _copy(name, tmp_path):
    import shutil
    return Path(shutil.copytree(TS_MAP / name, tmp_path / name))


def _cli(root, out, **environ):
    import os
    return subprocess.run(
        [sys.executable, "-B", "-m", "graph_gen", "--root", str(root), "--out", str(out)],
        capture_output=True, text=True, cwd=Path(__file__).parent.parent, env={**os.environ, **environ}, timeout=60,
    )


def test_a11_1_typescript_project(monkeypatch):
    graph = _graph(TS_MAP / "typescript")
    monkeypatch.setattr(sys.modules[__name__], "VALID_SYM_KINDS", VALID_SYM_KINDS | {"enum"})
    assert validate_graph(graph) == []

    files = {n["path"]: n for n in graph["nodes"] if n["kind"] == "file"}
    assert list(files) == [
        "src/broken.ts", "src/index.ts", "src/shapes.ts", "src/ui/Button.tsx", "src/util/index.ts", "src/worker.mts",
        "types/globals.d.ts",
    ]
    assert {n["lang"] for n in files.values()} == {"typescript"}
    assert [path for path, n in files.items() if "declaration" in n] == ["types/globals.d.ts"]
    assert files["types/globals.d.ts"]["declaration"] is True

    symbols = {n["id"]: n["symKind"] for n in graph["nodes"] if n["kind"] == "symbol"}
    assert symbols == {
        "src/shapes.ts::Color": "enum",
        "src/shapes.ts::Shape": "interface",
        "src/shapes.ts::Circle": "class",
        "src/shapes.ts::constructor": "method",
        "src/shapes.ts::area": "method",
        "src/shapes.ts::describe": "method",
        "src/shapes.ts::parse": "function",
        "src/shapes.ts::parse~1": "function",
        "src/shapes.ts::parse~2": "function",
        "src/ui/Button.tsx::Props": "type",
        "src/ui/Button.tsx::Button": "function",
        "src/util/index.ts::Greeting": "type",
        "src/util/index.ts::greet": "function",
        "src/worker.mts::startWorker": "function",
        "types/globals.d.ts::greet": "function",
        "types/globals.d.ts::onlyDeclared": "function",
    }
    signature = {n["id"]: n.get("signature") for n in graph["nodes"]}
    assert signature["src/worker.mts::startWorker"] == "function startWorker(): Promise<void>"
    assert signature["src/shapes.ts::Color"] is None
    assert _edges(graph, "def") == {(symbol.split("::")[0], symbol) for symbol in symbols}
    assert _edges(graph, "import") == {
        ("src/index.ts", "src/shapes.ts"),  # a re-export through a .js name
        ("src/index.ts", "src/ui/Button.tsx"),  # a re-export through an alias
        ("src/index.ts", "src/util/index.ts"),  # an alias to a folder
        ("src/shapes.ts", "src/util/index.ts"),
        ("src/shapes.ts", "src/worker.mts"),  # .mjs means .mts
        ("src/ui/Button.tsx", "src/shapes.ts"),
        ("src/ui/Button.tsx", "src/util/index.ts"),
        ("src/worker.mts", "src/shapes.ts"),
    }
    assert _edges(graph, "ref") == {
        ("src/shapes.ts::Circle", "src/util/index.ts::Greeting"),
        ("src/shapes.ts::Circle", "src/worker.mts::startWorker"),
        ("src/ui/Button.tsx::Button", "src/shapes.ts::Color"),
        ("src/ui/Button.tsx::Button", "src/util/index.ts::greet"),
        ("src/worker.mts::startWorker", "src/util/index.ts::greet"),  # not the declaration of the same name
        ("src/worker.mts::startWorker", "types/globals.d.ts::onlyDeclared"),  # only declared, nowhere defined
    }
    assert {field: graph["meta"][field] for field in NEW_META} == {
        "unmappedFiles": {".js": 1},
        "unparsedFiles": ["src/broken.ts"],
        "unresolvedImports": [{"path": "src/ui/Button.tsx", "import": "@/gone"}],
    }


def test_a11_2_mixed_repository_is_one_graph():
    graph = _graph(TS_MAP / "mixed")
    assert validate_graph(graph) == []
    language = {n["path"]: n["lang"] for n in graph["nodes"] if n["kind"] == "file"}
    assert language == {
        "app/render.py": "python", "app/server.py": "python", "web/client.ts": "typescript", "web/render.ts": "typescript",
    }
    # `send` and `serve` are each called from the other language, and `render` exists in both.
    assert _edges(graph, "ref") == {
        ("app/server.py::serve", "app/render.py::render"), ("web/client.ts::send", "web/render.ts::render"),
    }
    assert _edges(graph, "import") == {("app/server.py", "app/render.py"), ("web/client.ts", "web/render.ts")}
    for edge in graph["edges"]:
        assert len({language[edge[end].split("::")[0]] for end in ("src", "dst")}) == 1
    assert not NEW_META & graph["meta"].keys()


def test_a11_2_typescript_changes_nothing_for_python(tmp_path):
    mixed = _copy("mixed", tmp_path)
    both = _graph(mixed)
    for path in (mixed / "web").iterdir():
        path.unlink()
    python = _graph(mixed)
    count = len(python["nodes"])
    # Whole nodes, ranks included, and in the same place (BC-2).
    assert json.dumps(both["nodes"][:count]) == json.dumps(python["nodes"])
    assert [e for e in both["edges"] if e["src"].startswith("app/")] == python["edges"]
    assert both["meta"]["repoHash"] != python["meta"]["repoHash"]


def test_a11_2_ranks_of_both_languages_share_one_scale(tmp_path):
    root = _copy("mixed", tmp_path)
    (root / "web" / "extra.ts").write_text("export function extra() {}\n", encoding="utf-8")
    rank = {n["id"]: n["rank"] for n in _graph(root)["nodes"]}
    # The two render functions have the same place in their own language.
    assert rank["web/render.ts::render"] == pytest.approx(rank["app/render.py::render"])


def test_a11_1_python_only_repository_never_loads_the_grammar(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    write_fixtures(root)
    trap = tmp_path / "trap"
    trap.mkdir()
    (trap / "tree_sitter_typescript.py").write_text("raise SystemExit('loaded')\n", encoding="utf-8")
    out = tmp_path / "out.json"
    result = _cli(root, out, PYTHONPATH=str(trap))
    assert result.returncode == 0, result.stderr
    assert json.loads(out.read_text(encoding="utf-8"))["meta"].keys() == {"backend", "repoHash", "generatedAt"}
    (root / "a.ts").write_text("", encoding="utf-8")
    assert "loaded" in _cli(root, out, PYTHONPATH=str(trap)).stderr  # the trap works


def test_a11_1_missing_parser_stops_the_command(tmp_path):
    trap = tmp_path / "trap"
    trap.mkdir()
    (trap / "tree_sitter_typescript.py").write_text("raise ModuleNotFoundError('gone')\n", encoding="utf-8")
    out = tmp_path / "out.json"
    result = _cli(TS_MAP / "mixed", out, PYTHONPATH=str(trap))
    assert result.returncode != 0
    assert "tree-sitter-typescript" in result.stderr and "Traceback" not in result.stderr
    assert not out.exists()  # no empty and no half map


def test_a11_1_missing_parser_stops_an_unchanged_incremental_build(monkeypatch):
    import ts_parse
    prev = _graph(TS_MAP / "mixed")
    monkeypatch.setitem(sys.modules, "tree_sitter_typescript", None)
    ts_parse._parser.cache_clear()
    with pytest.raises(ts_parse.ParserMissing):
        _graph(TS_MAP / "mixed", prev=prev)
    ts_parse._parser.cache_clear()


def test_a11_1_kata_folder_is_skipped(tmp_path):
    for folder in (".kata/worktrees/x", "node_modules/pkg", "_kata_tmp", "src"):
        (tmp_path / folder).mkdir(parents=True)
        for name in ("a.py", "b.ts", "c.js"):
            (tmp_path / folder / name).write_text("", encoding="utf-8")
    graph = _graph(tmp_path)
    assert {n["path"] for n in graph["nodes"]} == {"src/a.py", "src/b.ts"}
    assert graph["meta"]["unmappedFiles"] == {".js": 1}


def test_a11_1_unmapped_files_are_counted(tmp_path):
    for name in ("a.js", "b.js", "c.JSX", "d.go", "e.rs", "f.java", "g.md", "h.json", "i.py"):
        (tmp_path / name).write_text("", encoding="utf-8")
    graph = _graph(tmp_path)
    assert graph["meta"]["unmappedFiles"] == {".go": 1, ".java": 1, ".js": 2, ".jsx": 1, ".rs": 1}
    assert list(graph["meta"]["unmappedFiles"]) == [".go", ".java", ".js", ".jsx", ".rs"]
    assert not {"unparsedFiles", "unresolvedImports"} & graph["meta"].keys()


def test_a11_1_unreadable_file_is_listed(tmp_path, monkeypatch):
    for name in ("a.ts", "b.ts"):
        (tmp_path / name).write_text('import "./a"', encoding="utf-8")
    real = Path.read_bytes

    def read(self):
        if self.name == "a.ts":
            raise PermissionError(self)
        return real(self)

    monkeypatch.setattr(Path, "read_bytes", read)
    graph = _graph(tmp_path)
    assert graph["meta"]["unparsedFiles"] == ["a.ts"]
    assert [n["id"] for n in graph["nodes"]] == ["b.ts"] and graph["edges"] == []


def test_a11_1_malformed_tsconfig_is_listed(tmp_path):
    (tmp_path / "a.ts").write_text("", encoding="utf-8")
    (tmp_path / "tsconfig.json").write_text("{", encoding="utf-8")
    assert _graph(tmp_path)["meta"]["unparsedFiles"] == ["tsconfig.json"]


def test_a11_1_a_name_of_the_own_file_is_no_reference(tmp_path):
    for name in ("a.ts", "b.ts"):
        (tmp_path / name).write_text("type Props = {}\nexport function use(p: Props) {}\n", encoding="utf-8")
    assert _edges(_graph(tmp_path), "ref") == set()


def test_a11_1_declaration_is_the_last_choice(tmp_path):
    (tmp_path / "a.d.ts").write_text("declare function one(): void;\ndeclare function two(): void;\n", encoding="utf-8")
    (tmp_path / "b.ts").write_text("export function one() {}\n", encoding="utf-8")
    (tmp_path / "c.ts").write_text("export function use() { one(); two(); }\n", encoding="utf-8")
    assert _edges(_graph(tmp_path), "ref") == {("c.ts::use", "b.ts::one"), ("c.ts::use", "a.d.ts::two")}


def test_a11_1_file_without_symbols_has_no_references(tmp_path):
    (tmp_path / "a.ts").write_text("export function one() {}\n", encoding="utf-8")
    (tmp_path / "b.ts").write_text("one();\n", encoding="utf-8")
    assert _edges(_graph(tmp_path), "ref") == set()


def test_a11_1_lists_in_meta_are_sorted(tmp_path):
    names = [f"{letter}.ts" for letter in "abcdefgh"]
    (tmp_path / "tsconfig.json").write_text('{"compilerOptions": {"paths": {"@/*": ["./*"]}}}', encoding="utf-8")
    for name in names:
        (tmp_path / f"bad-{name}").write_text("function (", encoding="utf-8")
        (tmp_path / name).write_text('import "@/z";\nimport "@/y";\nimport "@/z";\n', encoding="utf-8")
    meta = _graph(tmp_path)["meta"]
    assert meta["unparsedFiles"] == [f"bad-{name}" for name in names]
    assert meta["unresolvedImports"] == [{"path": name, "import": spec} for name in names for spec in ("@/y", "@/z")]


def test_a11_1_explicit_file_list(tmp_path):
    root = _copy("typescript", tmp_path)
    names = ["src/ui/Button.tsx", "src/util/index.ts", "src/legacy.js"]
    graph = _graph(root, files=[root / name for name in names])
    assert [n["path"] for n in graph["nodes"] if n["kind"] == "file"] == names[:2]
    assert _edges(graph, "import") == {("src/ui/Button.tsx", "src/util/index.ts")}
    assert graph["meta"]["unmappedFiles"] == {".js": 1}
    # A file that exists but is not in the list is no unresolved import.
    alone = _graph(root, files=[root / "src/ui/Button.tsx"])
    assert _edges(alone, "import") == set()
    assert alone["meta"]["unresolvedImports"] == [{"path": "src/ui/Button.tsx", "import": "@/gone"}]


def test_a11_1_incremental_build_reuses_unchanged_files(tmp_path, monkeypatch):
    import ts_graph
    root = _copy("typescript", tmp_path)
    first = json.loads(json.dumps(_graph(root)))
    parsed = []
    real = ts_graph.extract_symbols
    monkeypatch.setattr(ts_graph, "extract_symbols", lambda data, rel: parsed.append(rel) or real(data, rel))
    assert _graph(root, prev=first) == first
    assert parsed == ["src/broken.ts"]  # listed again, so tried again

    parsed.clear()
    shapes = root / "src" / "shapes.ts"
    shapes.write_text(shapes.read_text(encoding="utf-8") + "\nexport const added = () => 1;\n", encoding="utf-8")
    second = _graph(root, prev=first)
    assert parsed == ["src/broken.ts", "src/shapes.ts"]
    assert second == _graph(root)  # edges from unchanged files to the changed one are still there


def test_a11_1_incremental_build_follows_files_that_come_and_go(tmp_path):
    root = _copy("typescript", tmp_path)
    first = json.loads(json.dumps(_graph(root)))
    (root / "src" / "gone.ts").write_text("export const missing = 1;\n", encoding="utf-8")
    (root / "src" / "util" / "index.ts").unlink()
    second = _graph(root, prev=first)
    assert ("src/ui/Button.tsx", "src/gone.ts") in _edges(second, "import")
    assert {(e["path"], e["import"]) for e in second["meta"]["unresolvedImports"]} == {
        ("src/index.ts", "@util"), ("src/shapes.ts", "@util"), ("src/ui/Button.tsx", "@/util/index"),
    }
    assert ("src/worker.mts::startWorker", "types/globals.d.ts::greet") in _edges(second, "ref")
    ids = {n["id"] for n in second["nodes"]}
    assert all(e["src"] in ids and e["dst"] in ids for e in second["edges"])
    assert second == _graph(root)


def _write_all(root, files):
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")


def test_a11_1_aliases_of_referenced_projects(tmp_path):
    _write_all(tmp_path, {
        "tsconfig.json": '{"files": [], "references": [{"path": "./tsconfig.app.json"}, {"path": "./tsconfig.node.json"}]}',
        "tsconfig.app.json": '{"compilerOptions": {"paths": {"@/*": ["./src/*"]}}, "include": ["src"]}',
        "tsconfig.node.json": '{"compilerOptions": {"paths": {"@/*": ["./scripts/*"]}}, "include": ["vite.config.ts"]}',
        "src/a.ts": "import '@/b'; import '@/gone'; import 'react';", "src/b.ts": "", "scripts/b.ts": "", "tests/a.ts": "import '@/b';",
    })
    graph = _graph(tmp_path)
    assert _edges(graph, "import") == {("src/a.ts", "src/b.ts"), ("tests/a.ts", "src/b.ts"), ("tests/a.ts", "scripts/b.ts")}
    assert graph["meta"]["unresolvedImports"] == [{"path": "src/a.ts", "import": "@/gone"}]
    assert "unparsedFiles" not in graph["meta"]


def test_a11_1_a_missing_configuration_is_listed_with_what_it_leaves_open(tmp_path):
    _write_all(tmp_path, {
        "tsconfig.json": '{"extends": "@org/config/tsconfig.json"}', "package.json": '{"dependencies": {"react": "19"}}',
        "a.ts": "import '@/b'; import 'react'; import 'node:fs'; import './b';", "b.ts": "",
    })
    graph = _graph(tmp_path)
    assert graph["meta"]["unparsedFiles"] == ["node_modules/@org/config/tsconfig.json"]
    assert graph["meta"]["unresolvedImports"] == [{"path": "a.ts", "import": "@/b"}]
    assert _edges(graph, "import") == {("a.ts", "b.ts")}


# --- an incremental build gives the same map as a full one ---------------------

_BEFORE = {
    "a.ts": "import './b'; import './gone'; import '@/c';\nexport function useA() { late(); early(); }\n",
    "gone.ts": "export function early() {}\n", "z.ts": "export function early() {}\nexport function late() {}\n",
    "tsconfig.json": '{"compilerOptions": {"paths": {"@/*": ["./lib/*"]}}}', "broken.ts": "function (",
    "a.py": "import b\nimport gone\nfrom pkg import mod\n\ndef use_a():\n    late()\n    early()\n",
    "gone.py": "def early():\n    pass\n", "z.py": "def early():\n    pass\n\ndef late():\n    pass\n\ndef late():\n    pass\n",
}
_ADDED = {
    "b.ts": "export function late() {}\n", "lib/c.ts": "", "b.py": "def late():\n    pass\n", "pkg/__init__.py": "", "pkg/mod.py": "import z\n",
}


@pytest.mark.parametrize("change", ["nothing", "added", "deleted", "renamed", "edited", "configured"])
@pytest.mark.parametrize("suffix", [".ts", ".py", ""])
def test_a11_2_incremental_build_equals_a_full_one(tmp_path, change, suffix):
    def write(files):
        _write_all(tmp_path, {rel: text for rel, text in files.items() if rel.endswith((suffix, ".json"))})

    write(_BEFORE)
    first = _graph(tmp_path)
    before = json.dumps(first)
    if change == "added":
        write(_ADDED)
    elif change == "configured":
        write({**_ADDED, "tsconfig.json": '{"compilerOptions": {"paths": {"@/*": ["./*"]}}}'})
        first = _graph(tmp_path)
        before = json.dumps(first)
        write({"tsconfig.json": _BEFORE["tsconfig.json"]})
    elif change == "edited":
        write({"z.ts": "export function late() {}\n", "z.py": "def late():\n    pass\n"})
    elif change != "nothing":
        for path in list(tmp_path.glob("gone.*")):
            path.unlink() if change == "deleted" else path.rename(path.with_stem("b"))
    second = _graph(tmp_path, prev=json.loads(before))
    assert json.dumps(second) == json.dumps(_graph(tmp_path))  # order and ranks too
    assert (_edges(second, "import") == _edges(first, "import")) == (change in ("nothing", "edited") or (change, suffix) == ("configured", ".py"))
    _graph(tmp_path, prev=first)
    assert json.dumps(first) == before  # the earlier map is only read


def test_a11_2_a_map_from_another_backend_is_not_reused(tmp_path):
    _write_all(tmp_path, _BEFORE)
    first = _graph(tmp_path)
    first["meta"]["backend"] = "grep-reduced"
    first["nodes"] = [n for n in first["nodes"] if n["kind"] == "file"]
    assert _graph(tmp_path, prev=first) == _graph(tmp_path, prev={}) == _graph(tmp_path)

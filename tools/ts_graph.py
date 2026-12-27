"""ts_graph.py: TypeScript symbols, imports and references for the code map (graph_gen.py).

Everything here works on source bytes and lists of paths. Only ``load_tsconfigs`` reads files, and only
inside the repository. Names and paths are resolved; types are not checked. Paths are repo-relative with
forward slashes. A file that cannot be parsed raises ``ts_parse.ParseFailed`` with its path.

Public API
----------
extract_symbols(data, rel) -> list[dict]    same shape as graph_gen._extract_symbols
imports(data, rel) -> list[str]             every module name as written, re-exports included
references(data, rel) -> list[str]          the names that the file calls, renders or uses as a type
is_declaration(rel) -> bool                 True for a ``.d.ts`` file
load_tsconfigs(root, rels) -> dict          the tsconfig files that apply to these files, for Resolver
Resolver(files, tsconfigs)                  module name -> file of the repository
"""

from __future__ import annotations

import json
import posixpath
import re
from collections.abc import Iterable, Iterator, Mapping
from pathlib import Path
from typing import Any

import ts_parse

# ---------------------------------------------------------------------------
# Syntax tree helpers. The walk uses its own stack: deeply nested source must not
# hit Python's recursion limit.
# ---------------------------------------------------------------------------


def _root(data: bytes, rel: str) -> Any:
    try:
        return ts_parse.parse(data, posixpath.splitext(rel)[1]).root_node
    except ts_parse.ParseFailed as exc:
        raise ts_parse.ParseFailed(f"{rel}: {exc}") from None


def _walk(root: Any) -> Iterator[Any]:
    """Every node, in source order, parents first."""
    stack = [root]
    while stack:
        node = stack.pop()
        yield node
        stack.extend(reversed(node.children))


def _text(node: Any) -> str:
    return node.text.decode("utf-8", errors="replace")


def _parts(node: Any) -> list[Any]:
    """The named children without comments."""
    return [child for child in node.named_children if child.type != "comment"]


def _is_capitalised(name: str) -> bool:
    return name[:1].isupper()


def is_declaration(rel: str) -> bool:
    return rel.lower().endswith((".d.ts", ".d.mts", ".d.cts"))


# ---------------------------------------------------------------------------
# Symbols
# ---------------------------------------------------------------------------

_NAMED = {
    "function_declaration": "function",
    "generator_function_declaration": "function",
    "function_signature": "function",  # an overload, or a function in a declaration file
    "class_declaration": "class",
    "abstract_class_declaration": "class",
    "interface_declaration": "interface",
    "type_alias_declaration": "type",
    "enum_declaration": "enum",
}
_CLASS_MEMBERS = ("method_definition", "method_signature", "abstract_method_signature", "public_field_definition")
_SYMBOL_NODES = {*_NAMED, *_CLASS_MEMBERS, "variable_declarator", "export_statement"}
_FUNCTION_VALUES = ("arrow_function", "function_expression", "generator_function")
_WRAPPERS = ("parenthesized_expression", "as_expression", "satisfies_expression", "non_null_expression")
_COMPONENT_TYPE = re.compile(r"(V?FC|\w*Component(Type|Class)?)")


def extract_symbols(data: bytes, rel: str) -> list[dict]:
    """Return ``{name, symKind, span, signature}`` for each symbol, in source order.

    Functions (each overload counts), classes and their methods, interfaces, type aliases, enums, and exported
    constants that hold a function or a component. A constant also counts as exported when ``export { X }`` or
    ``export default X`` names it. A default export without a name is called ``default``.
    """
    root = _root(data, rel)
    exported = _exported_names(root)
    symbols: list[dict] = []

    def add(name_node: Any, kind: str, span: Any, function: Any = None) -> None:
        name = "default" if name_node is None else " ".join(_text(name_node).split())
        start, end = span.start_point[0] + 1, span.end_point[0] + 1
        signature = None if function is None else _signature(name, kind, function)
        symbols.append({"name": name, "symKind": kind, "span": [start, end], "signature": signature})

    for node in _walk(root):
        if node.type not in _SYMBOL_NODES:
            continue
        name = node.child_by_field_name("name")
        value = node.child_by_field_name("value")
        if node.type in _NAMED and name is not None:
            kind = _NAMED[node.type]
            add(name, kind, node, node if kind == "function" else None)
        elif node.type in _CLASS_MEMBERS and node.parent.type == "class_body":
            if node.type != "public_field_definition":
                add(name, "method", node, node)
            elif value is not None and value.type in _FUNCTION_VALUES:
                add(name, "method", node, value)
        elif node.type == "variable_declarator" and name.type == "identifier" and _is_exported(node, name, exported):
            _add_value(add, name, node, value)
        elif node.type == "export_statement" and value is not None:
            _add_value(add, None, value, value)
    return symbols


def _add_value(add: Any, name: Any, span: Any, value: Any) -> None:
    """Add an exported constant (or a default export, name None) if it holds a function, component or class."""
    if value is None:  # `declare const f: () => void`, in a declaration file
        function = _declared_function(span)
        if function is not None:
            add(name, "function", span, function if function.type == "function_type" else None)
        return
    if value.type == "class":
        add(name, "class", span)
        return
    held = _held_function(value, component=name is None or _is_capitalised(_text(name)))
    if held is not None and not (name is None and held.type == "identifier"):
        add(name, "function", span, held if held.type in _FUNCTION_VALUES else None)


def _exported_names(root: Any) -> set[str]:
    """Names from this file that ``export { X }``, ``export default X``, ``export default memo(X)`` or ``export = X`` export."""
    names: set[str] = set()
    for node in root.named_children:
        if node.type != "export_statement" or node.child_by_field_name("source") is not None:
            continue
        for child in _parts(node):
            if child.type == "export_clause":
                names |= {_text(item.child_by_field_name("name")) for item in _parts(child)}
            elif child.type == "identifier":
                names.add(_text(child))
        value = node.child_by_field_name("value")
        held = None if value is None else _held_function(value, component=True)
        if held is not None and held.type == "identifier":
            names.add(_text(held))
    return names


def _is_exported(declarator: Any, name: Any, exported: set[str]) -> bool:
    outer = declarator.parent.parent  # declarator < lexical_declaration < outer
    if outer is not None and outer.type == "ambient_declaration":
        outer = outer.parent
    if outer is None:
        return False
    return outer.type == "export_statement" or (outer.type == "program" and _text(name) in exported)


def _held_function(value: Any, component: bool) -> Any:
    """The node that makes ``value`` a function or component, or None.

    A function counts, also inside a call by plain name or on ``React`` (``memo``, ``forwardRef``, ``cache``).
    A method call such as ``items.map(...)`` does not. For a component, a call that wraps a capitalised name
    (``withAuth(Page)``) and a ``styled`` value count too. Anything else needs types, which Kata does not have.
    """
    stack = [value]
    while stack:
        node = stack.pop()
        if node.type in _FUNCTION_VALUES:
            return node
        if component and node.type in ("call_expression", "binary_expression") and _leftmost(node) == "styled":
            return node
        if node.type in _WRAPPERS:
            stack.extend(_parts(node)[:1])
        elif node.type == "call_expression":
            callee = node.child_by_field_name("function")
            if callee.type == "member_expression" and _text(callee.child_by_field_name("object")) != "React":
                continue
            arguments = _parts(node.child_by_field_name("arguments"))
            if component:
                named = next((a for a in arguments if a.type == "identifier" and _is_capitalised(_text(a))), None)
                if named is not None:
                    return named
            stack.extend(reversed(arguments))
    return None


def _leftmost(node: Any) -> str:
    """The first name of a chain: ``styled`` in ``styled.div`` and in ``styled(Button)<Props>``."""
    while node is not None and node.type != "identifier":
        fields = (node.child_by_field_name(field) for field in ("function", "object", "left"))
        node = next((child for child in fields if child is not None), None)
    return "" if node is None else _text(node)


def _declared_function(declarator: Any) -> Any:
    """The type node of a constant without a value, if that type is a function or a React component."""
    annotation = declarator.child_by_field_name("type")
    if annotation is None:
        return None
    written = _parts(annotation)[0]
    if written.type == "function_type":
        return written
    base = written.child_by_field_name("name") if written.type == "generic_type" else written
    return written if _COMPONENT_TYPE.fullmatch(_text(base).rsplit(".", 1)[-1]) else None


def _signature(name: str, kind: str, function: Any) -> str:
    fields = {field: function.child_by_field_name(field) for field in ("type_parameters", "parameters", "parameter", "return_type")}
    text = {field: "" if node is None else _text(node) for field, node in fields.items()}
    if function.type == "function_type":  # `(a: string) => void`: the grammar leaves the colon out
        text["return_type"] = f": {text['return_type']}"
    parameters = text["parameters"] or f"({text['parameter']})"  # `x => x` has one bare parameter
    prefix = "function " if kind == "function" else ""
    return f"{prefix}{name}{text['type_parameters']}{parameters}{text['return_type']}"


# ---------------------------------------------------------------------------
# Imports and references
# ---------------------------------------------------------------------------


def imports(data: bytes, rel: str) -> list[str]:
    """Return every module name as written, in source order, repeats included.

    Covers ``import``, type-only imports, ``import x = require()``, re-exports, and ``import()`` and
    ``require()`` with a fixed text. A computed name cannot be read from the source.
    """
    found: list[str] = []
    for node in _walk(_root(data, rel)):
        source = None
        if node.type in ("import_statement", "export_statement", "import_require_clause"):
            source = node.child_by_field_name("source")
        elif node.type == "call_expression":
            callee = node.child_by_field_name("function")
            if callee.type == "import" or (callee.type == "identifier" and _text(callee) == "require"):
                source = next(iter(_parts(node.child_by_field_name("arguments"))), None)
        if source is not None and _is_fixed_text(source):
            found.append(_text(source)[1:-1])
    return found


def _is_fixed_text(node: Any) -> bool:
    if node.type == "template_string":
        return all(child.type != "template_substitution" for child in node.named_children)
    return node.type == "string"


def references(data: bytes, rel: str) -> list[str]:
    """Return the names that the file calls, creates, renders, extends or uses as a type, in source order."""
    found: list[str] = []
    for node in _walk(_root(data, rel)):
        if node.type == "call_expression":
            used = [node.child_by_field_name("function")]
        elif node.type == "new_expression":
            used = [node.child_by_field_name("constructor")]
        elif node.type == "extends_clause":
            used = [node.child_by_field_name("value")]
        elif node.type == "decorator":
            used = _parts(node)
        elif node.type in ("jsx_opening_element", "jsx_self_closing_element"):
            tag = node.child_by_field_name("name")  # none in `<>`; a small letter is an HTML element
            used = [tag] if tag is not None and _is_capitalised(_text(tag)) else []
        elif node.type == "member_expression":  # `Color.Red`, `Shape.create()`
            owner = node.child_by_field_name("object")
            used = [owner] if owner.type == "identifier" and _is_capitalised(_text(owner)) else []
        elif node.type == "type_identifier":
            used = [node]
        else:
            continue
        for target in used:
            if target is not None and target.type == "member_expression":
                target = target.child_by_field_name("property")
            if target is not None and target.type in ("identifier", "property_identifier", "type_identifier"):
                found.append(_text(target))
    return [name for name in found if name not in ("default", "constructor")]


# ---------------------------------------------------------------------------
# tsconfig.json
# ---------------------------------------------------------------------------

_TSCONFIG = "tsconfig.json"
_COMMENT = re.compile(r'("(?:\\.|[^"\\])*")|//[^\n]*|/\*.*?(?:\*/|\Z)', re.DOTALL)
_TRAILING_COMMA = re.compile(r'("(?:\\.|[^"\\])*")|,(?=\s*[}\]])')


def _read_config(data: bytes) -> dict | None:
    """Parse a tsconfig file (JSON with comments and trailing commas). None when it is malformed."""
    try:
        text = data.decode("utf-8-sig")
        for pattern in (_COMMENT, _TRAILING_COMMA):
            text = pattern.sub(lambda match: match[1] or " ", text)
        config = json.loads(text)
    except (ValueError, RecursionError):
        return None
    return config if isinstance(config, dict) else None


def _inside(folder: str, path: str) -> str | None:
    """Join and normalise. "" is the repository root; None means that the path leaves the repository."""
    joined = posixpath.normpath(posixpath.join(folder, path))
    if joined == ".." or joined.startswith(("../", "/")):
        return None
    return "" if joined == "." else joined


def _is_relative(spec: str) -> bool:
    return spec in (".", "..") or spec.startswith(("./", "../"))


def _extended(rel: str, config: dict) -> list[str]:
    """The files that this tsconfig extends, inside the repository. A package or an outside path is ignored."""
    value = config.get("extends")
    found = []
    for spec in value if isinstance(value, list) else [value]:
        if isinstance(spec, str) and _is_relative(spec):
            path = _inside(posixpath.dirname(rel), spec if spec.endswith(".json") else f"{spec}.json")
            if path:
                found.append(path)
    return found


def load_tsconfigs(root: str | Path, rels: Iterable[str]) -> dict[str, bytes]:
    """Read every ``tsconfig.json`` in or above the folders of ``rels``, and what those extend."""
    root = Path(root).resolve()
    folders = {""}
    for rel in rels:
        folder = posixpath.dirname(rel)
        while folder and folder not in folders:
            folders.add(folder)
            folder = posixpath.dirname(folder)
    waiting = [posixpath.join(folder, _TSCONFIG) for folder in folders]
    found: dict[str, bytes] = {}
    while waiting:
        rel = waiting.pop()
        if rel in found:
            continue
        try:
            path = (root / rel).resolve()
            if not path.is_relative_to(root) or not path.is_file():
                continue
            found[rel] = path.read_bytes()
        except ValueError:  # a name that cannot exist, such as one with a null character
            continue
        except (OSError, RuntimeError):
            found[rel] = b""  # it is there but unreadable: Resolver reports it as malformed
        waiting.extend(_extended(rel, _read_config(found[rel]) or {}))
    return dict(sorted(found.items()))


class Resolver:
    """Finds the file that a module name means.

    ``files``: every file of the repository, so that an existing ``x.js`` is known. ``resolve`` can therefore
    return a file that is not TypeScript. ``tsconfigs``: path -> content, from ``load_tsconfigs``.
    ``malformed`` lists the tsconfig files that could not be read; their aliases are unknown.
    """

    _SOURCE = (".ts", ".tsx", ".mts", ".cts", ".d.ts")
    _SCRIPT = (".js", ".jsx", ".mjs", ".cjs")
    _FROM_SCRIPT = {
        ".js": (".ts", ".tsx", ".d.ts"),
        ".jsx": (".tsx", ".ts", ".d.ts"),
        ".mjs": (".mts", ".d.mts"),
        ".cjs": (".cts", ".d.cts"),
    }

    def __init__(self, files: Iterable[str], tsconfigs: Mapping[str, bytes]) -> None:
        self.files = frozenset(files)
        read = {rel: _read_config(data) for rel, data in tsconfigs.items()}
        self.malformed = sorted(rel for rel, config in read.items() if config is None)
        self._configs = {rel: config or {} for rel, config in read.items()}
        self._settings: dict[str, tuple[str | None, dict[str, list[str]]]] = {}

    def resolve(self, spec: str, from_rel: str) -> str | None:
        """The file that ``spec`` means in the file ``from_rel``, or None (a package, or nothing)."""
        folder_only = spec.endswith("/") or posixpath.basename(spec) in (".", "..")
        for base in self.targets(spec, from_rel):
            for candidate in self._candidates(base, folder_only):
                if candidate in self.files:
                    return candidate
        return None

    def targets(self, spec: str, from_rel: str) -> list[str]:
        """The paths inside the repository that ``spec`` points to, without added endings, whether or not they exist."""
        if _is_relative(spec):
            found = [_inside(posixpath.dirname(from_rel), spec)]
        else:
            base_url, _ = self._settings_for(from_rel)
            found = self._alias_targets(spec, from_rel)
            if base_url is not None and not spec.startswith("/"):
                found.append(_inside(base_url, spec))
        return [path for path in found if path is not None]

    def is_unresolved_alias(self, spec: str, from_rel: str) -> bool:
        """True when ``spec`` matches ``paths`` but no file. An alias into ``node_modules`` is a package import."""
        if _is_relative(spec) or self.resolve(spec, from_rel) is not None:
            return False
        targets = self._alias_targets(spec, from_rel)
        return any(path is None or "node_modules" not in path.split("/") for path in targets)

    def _candidates(self, base: str, folder_only: bool) -> Iterator[str]:
        as_file = bool(base) and not folder_only
        index = posixpath.join(base, "index")
        if as_file:
            yield base
            yield from (base + ending for ending in self._SOURCE)
        yield from (index + ending for ending in self._SOURCE)
        if as_file:
            stem, ending = posixpath.splitext(base)
            yield from (stem + other for other in self._FROM_SCRIPT.get(ending, ()))
            yield from (base + other for other in self._SCRIPT)
        yield from (index + ending for ending in self._SCRIPT)

    def _alias_targets(self, spec: str, from_rel: str) -> list[str | None]:
        """What ``paths`` makes of ``spec``: an exact pattern first, then the longest text before ``*``."""
        _, paths = self._settings_for(from_rel)
        if spec in paths and "*" not in spec:
            return list(paths[spec])
        best: tuple[int, str, str] | None = None
        for pattern in paths:
            before, star, after = pattern.partition("*")
            if star and len(spec) >= len(before) + len(after) and spec.startswith(before) and spec.endswith(after):
                if best is None or len(before) > best[0]:
                    best = (len(before), pattern, spec[len(before) : len(spec) - len(after)])
        if best is None:
            return []
        return [_inside("", target.replace("*", best[2], 1)) for target in paths[best[1]]]

    def _settings_for(self, from_rel: str) -> tuple[str | None, dict[str, list[str]]]:
        """``baseUrl`` and ``paths`` of the nearest tsconfig.json, as paths of the repository."""
        folder = posixpath.dirname(from_rel)
        while folder and posixpath.join(folder, _TSCONFIG) not in self._configs:
            folder = posixpath.dirname(folder)
        if folder not in self._settings:
            self._settings[folder] = self._read_settings(folder)
        return self._settings[folder]

    def _read_settings(self, folder: str) -> tuple[str | None, dict[str, list[str]]]:
        # The file itself wins, then what it extends, the last one first. The first value found counts.
        found: dict[str, tuple[str, Any]] = {}
        waiting, seen = [posixpath.join(folder, _TSCONFIG)], set()
        while waiting:
            rel = waiting.pop()
            if rel in seen or rel not in self._configs:
                continue
            seen.add(rel)
            config = self._configs[rel]
            options = config.get("compilerOptions")
            for key, kind in (("baseUrl", str), ("paths", dict)):
                if isinstance(options, dict) and isinstance(options.get(key), kind):
                    found.setdefault(key, (posixpath.dirname(rel), options[key]))
            waiting.extend(_extended(rel, config))

        def place(base: str, path: str) -> str:
            rest = path.removeprefix("${configDir}")
            return posixpath.join(base, path) if rest == path else posixpath.join(folder, rest.lstrip("/"))

        base = place(*found["baseUrl"]) if "baseUrl" in found else None
        origin, patterns = found.get("paths", ("", {}))
        paths = {}
        for pattern, targets in patterns.items():
            written = [t for t in targets if isinstance(t, str)] if isinstance(targets, list) else []
            inside = [_inside("", place(origin if base is None else base, target)) for target in written]
            if kept := [target for target in inside if target is not None]:
                paths[pattern] = kept
        return (None if base is None else _inside("", base)), paths

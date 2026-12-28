"""ts_graph.py: TypeScript symbols, imports and references for the code map (graph_gen.py).

Everything here works on source bytes and lists of paths. Only ``load_tsconfigs`` reads files, and only
inside the repository and its installed packages. Names and paths are resolved; types are not checked. Paths are repo-relative with
forward slashes. A file that cannot be parsed raises ``ts_parse.ParseFailed`` with its path.

Public API
----------
extract_symbols(data, rel) -> list[dict]    same shape as graph_gen._extract_symbols
imports(data, rel) -> list[str]             every module name as written, re-exports included
references(data, rel) -> list[str]          the names that the file calls, renders or uses as a type
is_declaration(rel) -> bool                 True for a ``.d.ts`` file
load_tsconfigs(root, rels) -> dict          the tsconfig and package.json files that matter for these files
Resolver(files, tsconfigs)                  module name -> file of the repository
"""

from __future__ import annotations

import json
import posixpath
import re
from collections.abc import Iterable, Iterator, Mapping
from pathlib import Path
from typing import Any, NamedTuple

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
# tsconfig.json and package.json
# ---------------------------------------------------------------------------

_TSCONFIG = "tsconfig.json"
_PACKAGE = "package.json"
_COMMENT = re.compile(r'("(?:\\.|[^"\\])*")|//[^\n]*|/\*.*?(?:\*/|\Z)', re.DOTALL)
_TRAILING_COMMA = re.compile(r'("(?:\\.|[^"\\])*")|,(?=\s*[}\]])')
_DEPENDENCIES = ("dependencies", "devDependencies", "peerDependencies", "optionalDependencies")
_NODE_MODULES = frozenset(
    "assert assert/strict async_hooks buffer child_process cluster console constants crypto dgram diagnostics_channel dns"
    " dns/promises domain events fs fs/promises http http2 https inspector inspector/promises module net os path path/posix"
    " path/win32 perf_hooks process punycode querystring readline readline/promises repl stream stream/consumers"
    " stream/promises stream/web string_decoder sys timers timers/promises tls trace_events tty url util util/types v8 vm"
    " wasi worker_threads zlib".split()
)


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


def _in_node_modules(path: str) -> bool:
    return "node_modules" in path.split("/")


def _and_above(folder: str) -> Iterator[str]:
    """The folder and each one above it, up to the repository root ("")."""
    while folder:
        yield folder
        folder = posixpath.dirname(folder)
    yield ""


class _Link(NamedTuple):
    """Another configuration that a tsconfig names: the first of ``places`` that exists. ``name`` is for reports."""

    places: list[str]
    name: str


def _link(folder: str, paths: list[str]) -> _Link:
    places = [place for path in paths if (place := _inside(folder, path))]
    return _Link(places, posixpath.normpath(posixpath.join(folder, paths[-1])))


def _extended(rel: str, config: dict) -> list[_Link]:
    """The files that this tsconfig extends, the last one strongest. A package is looked up in ``node_modules``."""
    value, folder = config.get("extends"), posixpath.dirname(rel)
    found = []
    for spec in value if isinstance(value, list) else [value]:
        if not isinstance(spec, str) or not spec:
            continue
        written = [spec] if spec.endswith(".json") else [spec, f"{spec}.json"]
        if _is_relative(spec) or spec.startswith("/"):
            found.append(_link(folder, written))
        else:
            tries = [*written, f"{spec}/{_TSCONFIG}"]
            places = [_inside(posixpath.join(above, "node_modules"), path) for above in _and_above(folder) for path in tries]
            found.append(_Link([place for place in places if place], f"node_modules/{spec}"))
    return found


def _referenced(rel: str, config: dict) -> list[_Link]:
    """The projects that this tsconfig references: each path names a file, or a folder with a tsconfig.json."""
    value = config.get("references")
    paths = [entry.get("path") for entry in value if isinstance(entry, dict)] if isinstance(value, list) else []
    folder = posixpath.dirname(rel)
    return [
        _link(folder, [path if path.endswith(".json") else posixpath.join(path, _TSCONFIG)])
        for path in paths if isinstance(path, str)
    ]


def _read_inside(root: Path, rel: str) -> bytes | None:
    """The content of a file, None when it is not there, and nothing (b"") when it is there but unreadable.

    A link out of the repository counts as not there, except in ``node_modules``: package managers link there, and
    Kata links the installed packages into a worktree.
    """
    try:
        path = (root / rel).resolve()
        if not path.is_file() or not (path.is_relative_to(root) or _in_node_modules(rel)):
            return None
        return path.read_bytes()
    except ValueError:  # a name that cannot exist, such as one with a null character
        return None
    except (OSError, RuntimeError):
        return b""


def load_tsconfigs(root: str | Path, rels: Iterable[str]) -> dict[str, bytes]:
    """Read what decides about the import names in ``rels``: path -> content.

    From the folders of ``rels`` and every folder above: ``tsconfig.json``, ``tsconfig.*.json`` and ``package.json``.
    Also every configuration that those extend or reference.
    """
    root = Path(root).resolve()
    folders = {above for rel in rels for above in _and_above(posixpath.dirname(rel))} | {""}
    waiting: list[list[str]] = []
    for folder in sorted(folders):
        waiting += [[posixpath.join(folder, name)] for name in (_TSCONFIG, _PACKAGE)]
        try:
            waiting += [[posixpath.join(folder, path.name)] for path in (root / folder).glob("tsconfig.*.json")]
        except (OSError, ValueError):
            continue
    found: dict[str, bytes] = {}
    while waiting:
        for rel in waiting.pop():
            if rel not in found:
                data = _read_inside(root, rel)
                if data is None:
                    continue
                found[rel] = data
                if posixpath.basename(rel) != _PACKAGE:
                    config = _read_config(data) or {}
                    waiting += [link.places for link in _extended(rel, config) + _referenced(rel, config)]
            break
    return dict(sorted(found.items()))


def _pattern(path: str, exclude: bool) -> re.Pattern[str]:
    """An ``include`` or ``exclude`` entry as a pattern for whole paths. ``exclude`` also covers all below a folder."""
    parts = path.split("/") if path else []
    if exclude:
        while parts and parts[-1] == "**":
            parts.pop()
        if not parts:
            return re.compile(".*", re.DOTALL)
    elif not parts or not re.search(r"[.*?]", parts[-1]):  # a folder
        parts += ["**", "*"]
    elif parts[-1] == "**":
        parts.append("*")
    wild = {"*": "[^/]*", "?": "[^/]"}
    written = [
        "(?:[^/]+/)*" if part == "**" else "".join(wild.get(char, re.escape(char)) for char in part) + "/" for part in parts
    ]
    return re.compile("".join(written)[:-1] + ("(?:/.*)?" if exclude else ""), re.DOTALL)


class _Settings(NamedTuple):
    """What one configuration says, with what it extends. All paths are paths of the repository."""

    base_url: str | None
    paths: dict[str, list[str]]
    files: frozenset[str]
    include: list[re.Pattern[str]] | None  # None: unknown
    exclude: list[re.Pattern[str]]
    unread: frozenset[str]  # configurations that may define more import names, but could not be read

    def includes(self, rel: str) -> bool | None:
        """Whether the project names this file. None: unknown."""
        if rel in self.files:
            return True
        if self.include is None:
            return None
        return any(p.fullmatch(rel) for p in self.include) and not any(p.fullmatch(rel) for p in self.exclude)


class Meaning(NamedTuple):
    """What an import name means under one configuration."""

    resolved: str | None            # the file, or None
    targets: tuple[str, ...]        # the paths inside the repository that it points to, whether or not they exist
    alias: tuple[str | None, ...]   # those that come from ``paths``; None: outside the repository


class Resolver:
    """Finds the file that a module name means.

    ``files``: every file of the repository, so that an existing ``x.js`` is known. ``resolve`` can therefore
    return a file that is not TypeScript. ``tsconfigs``: path -> content, from ``load_tsconfigs``.
    ``malformed`` lists the tsconfig files that could not be read, and ``missing`` those that another one extends or
    references but that are not there. Their aliases are unknown: see ``is_unexplained``.

    Which configuration applies to a file: the nearest ``tsconfig.json`` and the projects that it references, as far
    as they include the file. If none does, the same in the folders above. If no project includes it at all, each may
    apply, the nearest ones first. A ``tsconfig.*.json`` beside or below that ``tsconfig.json`` may apply too, unless
    it leaves the file out. The configurations that leave the file out are asked last, for a name that the others do
    not know. Where several apply and disagree, ``resolve_all`` and ``meanings`` give every answer.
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
        self._packages = {posixpath.dirname(rel): _declared(read.pop(rel)) for rel in tsconfigs if posixpath.basename(rel) == _PACKAGE}
        self.malformed = sorted(rel for rel, config in read.items() if config is None)
        self._configs = {rel: config for rel, config in read.items() if config is not None}
        self._known = frozenset(read)
        named = {self._pick(link) for rel, config in self._configs.items() for link in _extended(rel, config) + _referenced(rel, config)}
        self.missing = sorted(named - self._known)
        self._beside: dict[str, list[str]] = {}  # folder -> its tsconfig.*.json files
        for rel in sorted(self._known):
            folder, name = posixpath.split(rel)
            if name != _TSCONFIG and name.startswith("tsconfig.") and name.endswith(".json"):
                self._beside.setdefault(folder, []).append(rel)
        self._projects: dict[str, list[str]] = {}
        self._settings: dict[str, _Settings] = {}
        self._applying: dict[str, list[list[_Settings]]] = {}

    def resolve(self, spec: str, from_rel: str) -> str | None:
        """The file that ``spec`` means in the file ``from_rel``, or None (a package, or nothing)."""
        return next(iter(self.resolve_all(spec, from_rel)), None)

    def resolve_all(self, spec: str, from_rel: str) -> list[str]:
        """Every file that ``spec`` may mean, the most likely one first."""
        return list(dict.fromkeys(m.resolved for m in self.meanings(spec, from_rel) if m.resolved is not None))

    def targets(self, spec: str, from_rel: str) -> list[str]:
        """The paths inside the repository that ``spec`` points to, without added endings, whether or not they exist."""
        return list(dict.fromkeys(path for m in self.meanings(spec, from_rel) for path in m.targets))

    def is_unresolved_alias(self, spec: str, from_rel: str) -> bool:
        """True when ``spec`` matches ``paths`` but no file. An alias into ``node_modules`` is a package import."""
        found = self.meanings(spec, from_rel)
        return not any(m.resolved for m in found) and any(p is None or not _in_node_modules(p) for m in found for p in m.alias)

    def is_unexplained(self, spec: str, from_rel: str) -> bool:
        """True when ``spec`` leads to no file, is no known package, and a configuration that may define it is unread.

        Known are the modules of Node.js and the dependencies in the ``package.json`` files above ``from_rel``.
        """
        if _is_relative(spec) or not self.unread(from_rel) or self._is_package(spec, from_rel):
            return False
        found = self.meanings(spec, from_rel)
        return not any(m.resolved or any(p and _in_node_modules(p) for p in m.alias) for m in found)

    def unread(self, from_rel: str) -> list[str]:
        """The configurations that may define import names for this file, but could not be read."""
        return sorted({name for level in self._levels(from_rel) for settings in level for name in settings.unread})

    def meanings(self, spec: str, from_rel: str) -> list[Meaning]:
        """What ``spec`` means under each configuration that applies, without repeats. Never empty."""
        if _is_relative(spec):
            target = _inside(posixpath.dirname(from_rel), spec)
            return [self._meaning(spec, [] if target is None else [target])]
        explained: list[Meaning] = []
        others: list[Meaning] = []
        for level in self._levels(from_rel):
            for settings in level:
                alias = _alias_targets(spec, settings.paths)
                targets = [path for path in alias if path is not None]
                if settings.base_url is not None and not spec.startswith("/"):
                    from_base = _inside(settings.base_url, spec)
                    targets += [] if from_base is None else [from_base]
                meaning = self._meaning(spec, targets, alias)
                (explained if meaning.resolved or alias else others).append(meaning)
            if explained:
                break
        return list(dict.fromkeys(explained or others)) or [Meaning(None, (), ())]

    def _meaning(self, spec: str, targets: list[str], alias: Iterable[str | None] = ()) -> Meaning:
        folder_only = spec.endswith("/") or posixpath.basename(spec) in (".", "..")
        candidates = (candidate for base in targets for candidate in self._candidates(base, folder_only))
        return Meaning(next((c for c in candidates if c in self.files), None), tuple(targets), tuple(alias))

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

    def _is_package(self, spec: str, from_rel: str) -> bool:
        if spec.startswith("node:") or spec in _NODE_MODULES:
            return True
        name = "/".join(spec.split("/")[: 2 if spec.startswith("@") else 1])
        names = {name, f"@types/{name.removeprefix('@').replace('/', '__')}"}
        return any(names & self._packages.get(folder, set()) for folder in _and_above(posixpath.dirname(from_rel)))

    def _pick(self, link: _Link) -> str:
        return next((place for place in link.places if place in self._known), link.name)

    def _levels(self, from_rel: str) -> list[list[_Settings]]:
        """The configurations that apply to a file, in groups. A later group counts only for names unknown before it."""
        if from_rel not in self._applying:
            self._applying[from_rel] = self._find_levels(from_rel)
        return self._applying[from_rel]

    def _find_levels(self, from_rel: str) -> list[list[_Settings]]:
        levels: list[list[_Settings]] = []
        others: list[str] = []
        for folder in _and_above(posixpath.dirname(from_rel)):
            own = posixpath.join(folder, _TSCONFIG)
            projects = self._with_references(own) if own in self._known else []
            others += [rel for rel in self._beside.get(folder, []) if rel not in projects]
            if folder and not projects:
                continue
            level = [self._settings_for(rel) for rel in projects + others]
            # Only a tsconfig.json or a project that it references decides: a base file includes everything by default.
            if any(settings.includes(from_rel) for settings in level[: len(projects)]):
                known = [s for group in [*levels, level] for s in group]
                # Tools often follow an alias of a project that leaves the file out, so such a name is no package.
                left_out = [s._replace(unread=frozenset()) for s in known if s.includes(from_rel) is False]
                return [[s for s in known if s.includes(from_rel) is not False], left_out]
            levels.append(level)
            others = []
        return levels

    def _with_references(self, start: str) -> list[str]:
        if start not in self._projects:
            found: dict[str, None] = {}  # keeps the order
            waiting = [start]
            while waiting:
                rel = waiting.pop()
                if rel not in found:
                    found[rel] = None
                    waiting += reversed([self._pick(link) for link in _referenced(rel, self._configs.get(rel, {}))])
            self._projects[start] = list(found)
        return self._projects[start]

    def _settings_for(self, config: str) -> _Settings:
        if config not in self._settings:
            self._settings[config] = self._read_settings(config)
        return self._settings[config]

    def _read_settings(self, start: str) -> _Settings:
        # The file itself wins, then what it extends, the last one first. The first value found counts.
        found: dict[str, tuple[str, Any]] = {}
        unread: set[str] = set()
        include_known = True
        waiting, seen = [start], set()
        while waiting:
            rel = waiting.pop()
            if rel in seen:
                continue
            seen.add(rel)
            if rel not in self._configs:
                if not {"baseUrl", "paths"} <= found.keys():
                    unread.add(rel)
                include_known = include_known and "include" in found
                continue
            config = self._configs[rel]
            options = config.get("compilerOptions")
            options = options if isinstance(options, dict) else {}
            for key, kind, holder in (
                ("baseUrl", str, options), ("paths", dict, options),
                ("files", list, config), ("include", list, config), ("exclude", list, config),
            ):
                if isinstance(holder.get(key), kind):
                    found.setdefault(key, (rel, holder[key]))
            waiting.extend(self._pick(link) for link in _extended(rel, config))

        def place(origin: str, path: str) -> str | None:
            """Where a path starts. None in a package: that depends on the real folder behind the link."""
            rest = path.removeprefix("${configDir}")
            if rest != path:
                return posixpath.join(posixpath.dirname(start), rest.lstrip("/"))
            return None if _in_node_modules(origin) else posixpath.join(posixpath.dirname(origin), path)

        def listed(key: str) -> list[str]:
            origin, written = found.get(key, ("", []))
            placed = [place(origin, path) for path in written if isinstance(path, str)]
            return [inside for path in placed if path is not None and (inside := _inside("", path)) is not None]

        base = place(*found["baseUrl"]) if "baseUrl" in found else None
        if "baseUrl" in found and base is None:
            unread.add(found["baseUrl"][0])
        origin, patterns = found.get("paths", ("", {}))
        paths = {}
        for pattern, targets in patterns.items():
            kept = []
            for target in targets if isinstance(targets, list) else []:
                if not isinstance(target, str):
                    continue
                relative_to_base = base is not None and not target.startswith("${configDir}")
                placed = posixpath.join(base, target) if relative_to_base else place(origin, target)
                if placed is None:
                    unread.add(origin)
                elif (inside := _inside("", placed)) is not None:
                    kept.append(inside)
            if kept:
                paths[pattern] = kept
        everything = [] if "files" in found or "include" in found else [posixpath.dirname(start)]
        return _Settings(
            base_url=None if base is None else _inside("", base),
            paths=paths,
            files=frozenset(listed("files")),
            include=[_pattern(path, exclude=False) for path in listed("include") + everything] if include_known else None,
            exclude=[_pattern(path, exclude=True) for path in listed("exclude")],
            unread=frozenset(unread),
        )


def _declared(package: dict | None) -> set[str]:
    """The names of the dependencies in a package.json."""
    fields = [(package or {}).get(field) for field in _DEPENDENCIES]
    return {name for field in fields if isinstance(field, dict) for name in field}


def _alias_targets(spec: str, paths: dict[str, list[str]]) -> list[str | None]:
    """What ``paths`` makes of ``spec``: an exact pattern first, then the longest text before ``*``."""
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

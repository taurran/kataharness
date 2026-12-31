"""ts_surface.py: the TypeScript side of the contract checks (contract_edges.py, contract_gate.py).

Source files are parsed, never run. Names are followed; types are not computed. What cannot be read from the
source raises ``ValueError`` with the file and the name. Nothing is left out silently.

The surface of a contract folder is what each of its TypeScript files offers to another file:

- every export, whatever its form. A re-export carries the surface of its target when that lies in the contract,
  otherwise its own text (``X from "zod"``). ``export *`` is spelled out name by name.
- every declaration of the same file that an exported type uses, exported or not, and every import that it uses.
- ``declare global``, ``declare module "x"``, and all declarations of a file without imports or exports, because
  they apply everywhere.

Not part of it: function bodies, the values of constants and fields with a written type, comments, the types of
private members (their names are, as in TypeScript's own declaration files), and the implementation behind
overloads. Not pinned, for the review to look at: what a name from outside the contract folder means (a package,
another folder, or a global name, which is any name that the file neither declares nor imports), files that are not
TypeScript, and ``/// <reference>`` comments.

Public API
----------
surface_items(contract_root) -> list[str]           ``rel::text`` items, sorted, never empty
typescript_files(root) -> list[str]                 the TypeScript files of a contract folder
reads_imports(rel) -> bool                          True for a file that script_imports can read
script_imports(files, repo_root) -> list[Import]    what TypeScript and JavaScript files import
is_test_file(rel) -> bool                           Kata's test-file names, Python and TypeScript
"""

from __future__ import annotations

import fnmatch
import json
import posixpath
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any, NamedTuple

import graph_gen
import ts_graph
import ts_parse

_JAVASCRIPT = (".js", ".jsx", ".mjs", ".cjs")
_COMMENTS = ("comment", "html_comment")
_FUNCTIONS = ("function_declaration", "generator_function_declaration", "function_signature")
_FUNCTION_VALUES = ("arrow_function", "function_expression", "generator_function")
_CLASSES = ("class_declaration", "abstract_class_declaration", "class")
_NAMESPACES = ("internal_module", "module")
_METHODS = ("method_definition", "method_signature", "abstract_method_signature")
_AS_WRITTEN = ("interface_declaration", "type_alias_declaration", "enum_declaration", "import_alias")


def _suffix(rel: str) -> str:
    return posixpath.splitext(rel)[1].lower()


# ---------------------------------------------------------------------------
# Syntax tree helpers
# ---------------------------------------------------------------------------


def _parts(node: Any) -> list[Any]:
    """The children without comments."""
    return [child for child in node.children if child.type not in _COMMENTS]


def _named(node: Any) -> list[Any]:
    return [child for child in _parts(node) if child.is_named]


def _raw(node: Any) -> str:
    return node.text.decode("utf-8", errors="replace")


def _has(node: Any, kind: str) -> bool:
    return any(child.type == kind for child in node.children)


def _without_body(node: Any) -> list[Any]:
    """A function or class without its body. ``async`` and ``*`` belong to the body: the written result says it all."""
    body = node.child_by_field_name("body")
    return [child for child in _parts(node) if child != body and child.type not in ("async", "*")]


def _name(node: Any) -> str:
    """A name as written. A name in quotes loses them: ``export { x as "a-b" }``."""
    return _raw(node)[1:-1] if node.type == "string" else "".join(_raw(node).split())


def _untyped(label: str) -> ValueError:
    return ValueError(f"{label} has no written type. Write the type, because Kata pins only what the source says.")


def _tokens(nodes: list[Any], label: str) -> str:
    """The source text with one space between tokens, without comments and function bodies.

    What a formatter may change does not count: quotes, trailing commas, a leading ``|``, and ``,`` or ``;`` between
    members. It uses its own stack, because a long union is a deep tree.
    """
    words: list[str] = []
    stack = list(reversed(nodes))
    while stack:
        node = stack.pop()
        if isinstance(node, str):
            words.append(node)
        elif node.type in _COMMENTS or node.type == ";":
            continue
        elif node.type == "statement_block":
            words.append("{}")
        elif node.type == "class_body":
            words.append(_class_body(node, label))
        elif node.type in ("string", "template_string", "template_literal_type", "regex"):
            words.append(_literal(_raw(node)))
        elif not node.children:
            words.append(" ".join(_raw(node).split()))
        else:
            stack.extend(reversed(_layout(node)))
    return " ".join(words)


def _layout(node: Any) -> list[Any]:
    """The children that count, with one kind of separator in object types and interfaces."""
    children = _parts(node)
    if node.type in ("interface_body", "object_type"):
        members = [child for child in children[1:-1] if child.type not in (",", ";")]
        return [children[0], *(part for member in members for part in (member, ";")), children[-1]]
    if node.type in ("union_type", "intersection_type") and children[0].type in ("|", "&"):
        children = children[1:]
    following = [child.type for child in children[1:]] + [""]
    return [child for child, after in zip(children, following, strict=True) if child.type != "," or after not in (")", "]", "}", ">")]


def _literal(text: str) -> str:
    if text[0] == "'" and '"' not in text:
        return f'"{text[1:-1]}"'
    return text.replace("\r\n", "\n")


# ---------------------------------------------------------------------------
# Functions and classes: what is visible, and whether its types are written
# ---------------------------------------------------------------------------


def _check_function(node: Any, label: str) -> None:
    """Raise when a parameter or the result has no written type."""
    parameters = node.child_by_field_name("parameters")
    if parameters is None:  # `x => x`
        raise _untyped(f"{label}, parameter '{_raw(node.child_by_field_name('parameter'))}'")
    for parameter in _named(parameters):
        if parameter.child_by_field_name("type") is None:
            raise _untyped(f"{label}, parameter '{_tokens([parameter], label)}'")
    if node.child_by_field_name("return_type") is None and not _has(node, "set") and not _is_constructor(node):
        raise _untyped(f"{label}, its result")


def _is_constructor(node: Any) -> bool:
    return node.type in _METHODS and _name(node.child_by_field_name("name")) == "constructor" and not _has(node, "static")


def _held(value: Any) -> Any:
    """The function or class that a constant, a field or a default export holds directly, or None."""
    while value is not None and value.type == "parenthesized_expression":
        value = _named(value)[0]
    return value if value is not None and value.type in (*_FUNCTION_VALUES, "class") else None


def _value(value: Any, label: str) -> str:
    """The surface of a value without its own type: only a function or class can write its types itself."""
    held = _held(value)
    if held is None:
        raise _untyped(label)
    if held.type == "class":
        return _class(held, label)
    _check_function(held, label)
    return _tokens(_without_body(held), label)


def _class(node: Any, label: str) -> str:
    """A class with its decorators, which can stand before the word ``export``."""
    before = node.parent.children if node.parent.type == "export_statement" else []
    head = [part for part in before if part.type == "decorator"] + _without_body(node)
    return f"{_tokens(head, label)} {_class_body(node.child_by_field_name('body'), label)}"


def _is_private(member: Any) -> bool:
    if _is_constructor(member):  # its parameters can declare public members
        return False
    name = member.child_by_field_name("name")
    private = any(child.type == "accessibility_modifier" and _raw(child) == "private" for child in member.children)
    return private or (name is not None and name.type == "private_property_identifier")


def _members(body: Any) -> Iterator[Any]:
    """The members and decorators of a class that others can see. An implementation behind overloads is not."""

    def key(member: Any) -> tuple[str, bool]:
        return _name(member.child_by_field_name("name")), _has(member, "static")

    overloaded = {key(member) for member in body.children if member.type == "method_signature"}
    decorators: list[Any] = []
    for member in _named(body):
        if member.type == "decorator":
            decorators.append(member)
            continue
        if not _is_private(member):
            yield from decorators
        decorators = []
        if member.type == "class_static_block" or (member.type == "method_definition" and key(member) in overloaded):
            continue
        yield member


def _class_body(body: Any, label: str) -> str:
    lines: list[str] = []
    for member in _members(body):
        line = _member(member, label)
        if not (_is_private(member) and line in lines):
            lines.append(line)
    return " ".join(["{", *(f"{line} ;" for line in lines), "}"])


def _member(member: Any, label: str) -> str:
    name = member.child_by_field_name("name")
    if member.type in ("decorator", "index_signature"):
        return _tokens([member], label)
    if member.type not in (*_METHODS, "public_field_definition"):
        raise ValueError(f"{label}: Kata does not know the class member '{member.type}'")
    if _is_private(member):  # as in a declaration file: the name counts, the type does not
        if name.type == "private_property_identifier":
            return "#private"
        return f"private {'static ' if _has(member, 'static') else ''}{_tokens([name], label)}"
    label = f"{label}.{_name(name)}"
    if member.type in _METHODS:
        _check_function(member, label)
        return _tokens(_without_body(member), label)
    value = member.child_by_field_name("value")
    head = [child for child in _parts(member) if child != value and child.type != "="]
    if member.child_by_field_name("type") is not None:
        return _tokens(head, label)
    return f"{_tokens(head, label)} = {_value(value, label)}"


# ---------------------------------------------------------------------------
# The names that a declaration uses in its types
# ---------------------------------------------------------------------------


class _From(NamedTuple):
    """A name of another module. ``*`` is the whole module, ``=`` what ``require`` gives."""

    spec: str
    name: str
    type_only: bool = False


# In these a plain identifier is a name that the type depends on. Elsewhere it is a parameter or a property.
_VALUE_NAMES = (
    "type_query", "nested_type_identifier", "computed_property_name", "extends_clause", "enum_assignment", "import_alias",
)


def _uses(declaration: Any) -> set[str | _From]:
    found: set[str | _From] = set()
    stack = [(declaration, False)]
    while stack:
        node, values = stack.pop()
        if node.type in ("decorator", "statement_block"):
            continue
        if node.type == "class_body":
            stack.extend((member, False) for member in _members(node) if not _is_private(member))
            continue
        if node.type == "type_identifier" or (values and node.type == "identifier"):
            found.add(_raw(node))
        elif node.type == "call_expression" and node.child_by_field_name("function").type == "import":
            found |= {_From(_name(spec), "*") for spec in _named(node.child_by_field_name("arguments")) if spec.type == "string"}
        hidden = [node.child_by_field_name("body")] if node.type in _FUNCTION_VALUES else []
        if node.type in ("required_parameter", "optional_parameter") or node.child_by_field_name("type") is not None:
            hidden.append(node.child_by_field_name("value"))  # a default, or a value beside its type
        if node.type in ("object_assignment_pattern", "assignment_pattern"):
            hidden.append(node.child_by_field_name("right"))
        values = node.type in _VALUE_NAMES or (values and node.type != "type_arguments")
        stack.extend((child, values) for child in _parts(node) if child not in hidden)
    if declaration.type == "enum_declaration":  # `C = A | B` uses the enum's own members
        members = _named(declaration.child_by_field_name("body"))
        found -= {_name(member.child_by_field_name("name") or member) for member in members}
    return found


def _bound_names(pattern: Any) -> list[str]:
    """The names that a variable declaration creates, also by destructuring."""
    names: list[str] = []
    stack = [pattern]
    while stack:
        node = stack.pop()
        if node.type in ("identifier", "shorthand_property_identifier_pattern"):
            names.append(_raw(node))
        elif node.type in ("pair_pattern", "object_assignment_pattern", "assignment_pattern"):
            stack.append(node.child_by_field_name("value" if node.type == "pair_pattern" else "left"))
        else:
            stack.extend(reversed(_named(node)))
    return names


# ---------------------------------------------------------------------------
# One file, or the body of one namespace
# ---------------------------------------------------------------------------


class _Scope:
    """What a file or a namespace declares, imports and exports."""

    def __init__(self, contract: _Contract, rel: str, statements: list[Any], ambient: bool, parent: _Scope | None = None) -> None:
        self.contract, self.rel, self.ambient, self.parent = contract, rel, ambient, parent
        self.declared: dict[str, list[Any]] = {}
        self.imported: dict[str, _From] = {}
        # exported name -> (type only, a local name or another module's name or a value)
        self.exported: dict[str, list[tuple[bool, Any]]] = {}
        self.stars: list[str] = []
        self.everywhere: list[Any] = []     # `declare global`, `declare module "x"`, `export as namespace X`
        self.assigned: dict[str, str] = {}  # `f.version = 1` -> {"f": "f.version"}
        self.chosen = False                 # an export list or assignment: other declarations stay private
        for statement in statements:
            if statement.type == "import_statement":
                self._read_import(statement)
            elif statement.type == "export_statement":
                self._read_export(statement)
            else:
                self._declare(statement)
        is_module = any(statement.type in ("import_statement", "export_statement") for statement in statements)
        self.word = "export" if is_module or parent is not None else "global"
        if self.word == "global" or (ambient and not self.chosen):  # TypeScript exports these without the word
            for name in self.declared:
                self._export(name, name)

    # -- reading ------------------------------------------------------------

    def _export(self, name: str, source: Any, type_only: bool = False) -> None:
        sources = self.exported.setdefault(name, [])
        if (type_only, source) not in sources:
            sources.append((type_only, source))

    def _read_import(self, statement: Any) -> None:
        type_only = _has(statement, "type")
        for clause in _named(statement):
            if clause.type == "import_require_clause":
                self.imported[_raw(_named(clause)[0])] = _From(_name(clause.child_by_field_name("source")), "=", type_only)
            if clause.type != "import_clause":
                continue
            spec = _name(statement.child_by_field_name("source"))
            for part in _named(clause):
                if part.type == "identifier":
                    self.imported[_raw(part)] = _From(spec, "default", type_only)
                elif part.type == "namespace_import":
                    self.imported[_raw(_named(part)[0])] = _From(spec, "*", type_only)
                else:
                    for name, local, only in self._specifiers(part):
                        self.imported[local] = _From(spec, name, type_only or only)

    @staticmethod
    def _specifiers(clause: Any) -> Iterator[tuple[str, str, bool]]:
        for item in _named(clause):
            name = item.child_by_field_name("name")
            yield _name(name), _name(item.child_by_field_name("alias") or name), _has(item, "type")

    def _read_export(self, statement: Any) -> None:
        type_only = _has(statement, "type")
        source = statement.child_by_field_name("source")
        declaration = statement.child_by_field_name("declaration")
        inner = {part.type: part for part in _named(statement)}
        self.chosen = self.chosen or source is not None or "export_clause" in inner
        if source is not None and "namespace_export" in inner:
            self._export(_name(_named(inner["namespace_export"])[0]), _From(_name(source), "*"), type_only)
        elif source is not None and _has(statement, "*"):
            self.stars.append(_name(source))
        elif "export_clause" in inner:
            for name, alias, only in self._specifiers(inner["export_clause"]):
                self._export(alias, name if source is None else _From(_name(source), name), type_only or only)
        elif declaration is not None:
            names = self._declare(declaration)
            if names is None:
                raise self._unknown(declaration)
            for name in names:
                self._export("default" if _has(statement, "default") else name, name)
        elif _has(statement, "default") or _has(statement, "="):
            self.chosen = True
            value = _named(statement)[-1]
            self._export("default" if _has(statement, "default") else "=", _raw(value) if value.type == "identifier" else value)
        elif _has(statement, "namespace"):
            self.everywhere.append(statement)
        else:
            raise self._unknown(statement)

    def _unknown(self, node: Any) -> ValueError:
        line = node.start_point[0] + 1
        return ValueError(f"{self.rel}, line {line}: Kata does not know this form of export ({node.type})")

    def _declare(self, node: Any) -> list[str] | None:
        """Record a declaration and return its names. None: it is another kind of statement."""
        if node.type == "expression_statement":
            inner = _named(node)[0]
            if inner.type == "assignment_expression":
                owner = inner.child_by_field_name("left").child_by_field_name("object")
                if owner is not None and owner.type == "identifier":
                    self.assigned.setdefault(_raw(owner), "".join(_raw(inner.child_by_field_name("left")).split()))
            return self._declare(inner) if inner.type in _NAMESPACES else None
        if node.type == "ambient_declaration":
            if not _has(node, "global"):
                return self._declare(_named(node)[0])
            self.everywhere.append(node)
            return []
        if node.type in ("lexical_declaration", "variable_declaration"):
            return [name for part in _named(node) for name in self._declare(part) or []]
        if node.type == "variable_declarator":
            names = _bound_names(node.child_by_field_name("name"))
        elif node.type == "import_alias":
            names = [_raw(_named(node)[0])]
        elif node.type in (*_FUNCTIONS, *_CLASSES, *_NAMESPACES, *_AS_WRITTEN):
            name = node.child_by_field_name("name")
            if name.type == "string":
                self.everywhere.append(node)
                return []
            names = [_name(name).split(".")[0]]
        else:
            return None
        for name in names:
            self.declared.setdefault(name, []).append(node)
        return names

    # -- writing ------------------------------------------------------------

    def lines(self) -> tuple[list[str], set[str]]:
        """The surface, and the names that it uses but that this scope does not hold."""
        lines: list[str] = []
        used: set[str | _From] = set()
        shown: set[str | _From] = set()
        for name in sorted(self.exported):
            lines.append(f"{self.word} {name} = {self.text(name, used)}")
            shown |= {source for _, source in self.exported[name] if isinstance(source, str)}
        for spec in self.stars:
            target = self.contract.locate(spec, self.rel)
            if target is None:
                lines.append(f"export * from {json.dumps(spec)}")
                continue
            for name in sorted(self.contract.names(target, frozenset([self.rel])) - {"default", *self.exported}):
                text = "" if name.startswith("*") else f" = {self.contract.text(target, name)}"
                lines.append(f"export {name}{text}")
        lines += [self._everywhere(node, used) for node in self.everywhere]
        outside: set[str] = set()
        while waiting := sorted(used - shown, key=str):
            for use in waiting:
                shown.add(use)
                if isinstance(use, _From):
                    lines.append(f"import({json.dumps(use.spec)}) = {self.contract.follow(use, self.rel)}")
                elif use in self.declared:
                    lines.append(f"local {use} = {self.local(use, used)}")
                elif use in self.imported:
                    lines.append(f"import {use} = {self.contract.follow(self.imported[use]._replace(type_only=False), self.rel)}")
                else:
                    outside.add(use)
        return lines, outside

    def text(self, name: str, used: set | None = None, seen: frozenset = frozenset()) -> str:
        """The surface of one exported name."""
        texts = []
        for type_only, source in self.exported[name]:
            if isinstance(source, _From):
                text = self.contract.follow(source, self.rel, seen)
            elif isinstance(source, str):
                text = self.local(source, used, seen)
            else:
                if used is not None and _held(source) is not None:
                    used |= _uses(_held(source))
                text = _value(source, f"{self.rel}: {'the default export' if name == 'default' else 'the exported value'}")
            texts.append(f"type-only {text}" if type_only else text)
        return "\n".join(texts)

    def local(self, name: str, used: set | None = None, seen: frozenset = frozenset()) -> str:
        """The surface of a declaration or import of this scope. ``used`` collects the names in its types."""
        used = set() if used is None else used
        nodes = self.declared.get(name, [])
        if any(node.type == "function_signature" for node in nodes):  # overloads hide the implementation
            nodes = [node for node in nodes if node.type not in ("function_declaration", "generator_function_declaration")]
        texts = [self._declaration(node, name, used) for node in nodes]
        if name in self.imported:
            texts.append(self.contract.follow(self.imported[name], self.rel, seen))
        if texts:
            return "\n".join(texts)
        if self.parent is not None:
            return self.parent.local(name, used, seen)
        raise ValueError(f"{self.rel}: exports '{name}', which the file does not declare or import")

    def _declaration(self, node: Any, name: str, used: set) -> str:
        label = f"{self.rel}: {name}"
        used |= _uses(node)
        if node.type in _NAMESPACES:
            return self._block(node, f"namespace {_name(node.child_by_field_name('name'))}", used)
        if node.type in _CLASSES:
            return _class(node, label)
        if node.type in _AS_WRITTEN:
            return _tokens([node], label)
        typed = node.child_by_field_name("type") is not None
        if name in self.assigned and not typed:
            raise ValueError(f"{label}: '{self.assigned[name]}' is set outside the declaration. Write the property in a type.")
        if node.type in _FUNCTIONS:
            _check_function(node, label)
            return _tokens(_without_body(node), label)
        head = f"{node.parent.children[0].type} {_tokens([node.child_by_field_name('name')], label)}"
        if typed:
            return f"{head} {_tokens([node.child_by_field_name('type')], label)}"
        return f"{head} = {_value(node.child_by_field_name('value'), label)}"

    def _everywhere(self, node: Any, used: set) -> str:
        if node.type == "export_statement":
            return _tokens([node], self.rel)
        if node.type == "ambient_declaration":
            return self._block(node, "declare global", used)
        return self._block(node, f"declare module {json.dumps(_name(node.child_by_field_name('name')))}", used)

    def _block(self, node: Any, head: str, used: set) -> str:
        body = next((part for part in node.children if part.type == "statement_block"), None)
        if body is None:  # `declare module "x";`
            return head
        ambient = self.ambient or node.type == "ambient_declaration" or node.parent.type == "ambient_declaration"
        lines, outside = _Scope(self.contract, self.rel, _named(body), ambient, self).lines()
        used |= outside
        return " ".join([head, "{", *(f"{line} ;" for line in sorted(lines)), "}"])


# ---------------------------------------------------------------------------
# The whole contract folder
# ---------------------------------------------------------------------------


class _Contract:
    """Every TypeScript file of a contract folder, and how their names lead to each other."""

    def __init__(self, root: Path, rels: list[str]) -> None:
        configs = ts_graph.load_tsconfigs(root, rels)
        self._typescript = ts_graph.Resolver(rels, configs)
        self._any = ts_graph.Resolver(_files(root), configs)
        _refuse_malformed(self._any)
        self.scopes: dict[str, _Scope] = {}
        for rel in rels:
            try:
                tree = ts_parse.parse((root / rel).read_bytes(), _suffix(rel))
            except ts_parse.ParseFailed as exc:
                raise ts_parse.ParseFailed(f"{rel}: {exc}") from None
            self.scopes[rel] = _Scope(self, rel, _parts(tree.root_node), ts_graph.is_declaration(rel))

    def items(self) -> list[str]:
        return sorted(f"{rel}::{line}" for rel, scope in self.scopes.items() for line in scope.lines()[0])

    def locate(self, spec: str, rel: str) -> str | None:
        """The TypeScript file of the contract that ``spec`` means. None: it lies outside the contract."""
        found = self._typescript.resolve(spec, rel)
        if found is not None:
            return found
        other = self._any.resolve(spec, rel)
        if other is not None:
            raise ValueError(f"{rel}: '{spec}' means {other}, which is not TypeScript, so its types cannot be pinned")
        relative = spec in (".", "..") or spec.startswith(("./", "../"))
        if (relative and self._any.targets(spec, rel)) or self._any.is_unresolved_alias(spec, rel):
            raise ValueError(f"{rel}: '{spec}' does not exist in the contract folder")
        return None

    def names(self, rel: str, seen: frozenset[str] = frozenset()) -> set[str]:
        """Every exported name. ``* from "zod"`` stands for the unknown names of an outside module."""
        scope = self.scopes[rel]
        found = set(scope.exported)
        for spec in scope.stars:
            target = self.locate(spec, rel)
            if target is None:
                found.add(f"* from {json.dumps(spec)}")
            elif target not in seen:
                found |= self.names(target, seen | {rel}) - {"default"}
        return found

    def text(self, rel: str, name: str, seen: frozenset = frozenset()) -> str:
        """The surface of the export ``name`` of the file ``rel``, wherever it is declared."""
        if (rel, name) in seen:
            raise ValueError(f"{rel}: the export '{name}' leads back to itself")
        scope, seen = self.scopes[rel], seen | {(rel, name)}
        if name in scope.exported:
            return scope.text(name, seen=seen)
        if "=" in scope.exported:  # `export = X` is the whole module and its default
            whole = scope.text("=", seen=seen)
            return whole if name == "default" else f"{name} of {whole}"
        passed = frozenset(file for file, asked in seen if asked == name)
        for target in filter(None, (self.locate(spec, rel) for spec in scope.stars)):
            if name != "default" and name in self.names(target, passed):
                return self.text(target, name, seen)
        outside = sorted(found for found in self.names(rel) if found.startswith("* from "))
        if outside and name != "default":
            return f"{name} in {', '.join(outside)}"
        raise ValueError(f"{rel}: does not export '{name}', which another file of the contract uses")

    def follow(self, source: _From, rel: str, seen: frozenset = frozenset()) -> str:
        """The surface of a name that the file ``rel`` takes from another module."""
        target = self.locate(source.spec, rel)
        if target is None:
            text = f"{source.name} from {json.dumps(source.spec)}"
        elif source.name == "=" and "=" in self.scopes[target].exported:
            text = self.text(target, "=", seen)
        elif source.name in ("*", "="):
            text = self._whole(target, seen)
        else:
            text = self.text(target, source.name, seen)
        return f"type-only {text}" if source.type_only else text

    def _whole(self, rel: str, seen: frozenset) -> str:
        if (rel, "*") in seen:  # a file may export itself: `export * as self from "./self"`
            return f"* from {json.dumps(rel)}"
        seen = frozenset(entry for entry in seen if entry[1] == "*") | {(rel, "*")}  # each name starts its own chain
        lines = [name if name.startswith("* from ") else f"{name} = {self.text(rel, name, seen)}" for name in sorted(self.names(rel))]
        return " ".join(["{", *(f"{line} ;" for line in lines), "}"])


def _files(root: Path) -> list[str]:
    """Every file of a contract folder. TypeScript itself never reads ``node_modules`` as source."""
    found = (path.relative_to(root) for path in root.rglob("*") if path.is_file())
    return sorted(rel.as_posix() for rel in found if "node_modules" not in rel.parts)


def _refuse_malformed(resolver: ts_graph.Resolver) -> None:
    if resolver.malformed:
        raise ValueError(f"cannot read {', '.join(resolver.malformed)}, so the import names it defines are unknown")


def typescript_files(root: str | Path) -> list[str]:
    return [rel for rel in _files(Path(root)) if _suffix(rel) in ts_parse.SUFFIXES]


def surface_items(contract_root: str | Path) -> list[str]:
    """Return the TypeScript surface of a contract folder as sorted ``rel::text`` items (DESIGN L42).

    Raises ``ValueError`` for a folder without TypeScript, without an ``index.ts`` at its top or without any
    export, for a file that does not parse, and for an export whose type is not written.
    """
    root = Path(contract_root)
    rels = typescript_files(root)
    if not rels:
        raise ValueError(f"contract folder {str(contract_root)!r} holds no TypeScript file")
    if "index.ts" not in rels:
        raise ValueError(f"contract folder {str(contract_root)!r} holds TypeScript but no index.ts at its top")
    items = _Contract(root, rels).items()
    if not items:
        raise ValueError(f"contract folder {str(contract_root)!r} exports nothing, so there is no surface to pin")
    return items


# ---------------------------------------------------------------------------
# Imports of dependent files, and test files
# ---------------------------------------------------------------------------


class Import(NamedTuple):
    file: str
    spec: str                 # as written
    resolved: str | None      # the file of the repository, or None
    targets: tuple[str, ...]  # where it points inside the repository, whether or not anything is there


def reads_imports(rel: str) -> bool:
    return _suffix(rel) in (*ts_parse.SUFFIXES, *_JAVASCRIPT)


def script_imports(files: Iterable[str], repo_root: str | Path) -> list[Import]:
    """Return every import of these TypeScript and JavaScript files, in order.

    An unreadable file raises ``OSError``. A file that does not parse and a malformed tsconfig.json raise
    ``ValueError``. Not seen: a computed module name, a module named only in ``vi.mock`` or ``jest.mock``, and a
    workspace package imported by its package name.
    """
    root, files = Path(repo_root), list(files)
    if not files:
        return []
    resolver = ts_graph.Resolver(
        (path.relative_to(root).as_posix() for path in graph_gen._all_files(root)), ts_graph.load_tsconfigs(root, files),
    )
    _refuse_malformed(resolver)
    found = []
    for rel in files:
        # The TSX grammar also reads JavaScript, with or without JSX.
        parsed_as = rel if _suffix(rel) in ts_parse.SUFFIXES else f"{rel}.tsx"
        for spec in ts_graph.imports((root / rel).read_bytes(), parsed_as):
            found.append(Import(rel, spec, resolver.resolve(spec, rel), tuple(resolver.targets(spec, rel))))
    return found


def is_test_file(rel: str) -> bool:
    """True for Kata's test-file names.

    Python: any ``.py`` file in a ``tests`` folder, ``test_*.py`` and ``*_test.py``. TypeScript and JavaScript:
    ``*.test.*``, ``*.spec.*`` and any such file in a ``__tests__`` folder.
    """
    *folders, name = rel.replace("\\", "/").split("/")
    if name.endswith(".py"):
        patterns, folder = ("test_*.py", "*_test.py"), "tests"
    elif reads_imports(name):
        patterns, folder = ("*.test.*", "*.spec.*"), "__tests__"
    else:
        return False
    return folder in folders or any(fnmatch.fnmatchcase(name, pattern) for pattern in patterns)

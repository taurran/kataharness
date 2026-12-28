"""Tests for ts_graph.py: TypeScript symbols, imports, references and name resolution (A11.1, DESIGN L41)."""

from __future__ import annotations

import json
import os

import pytest

import ts_graph
import ts_parse


def symbols(source: str, rel: str = "a.ts") -> list[tuple[str, str]]:
    return [(s["name"], s["symKind"]) for s in ts_graph.extract_symbols(source.encode(), rel)]


def signatures(source: str, rel: str = "a.ts") -> list[str | None]:
    return [s["signature"] for s in ts_graph.extract_symbols(source.encode(), rel)]


# --- symbols ---------------------------------------------------------------


def test_a11_1_every_symbol_kind():
    source = """
function plain() { function inner() {} }
function* steps() {}
class Shape { constructor() {} area() {} get size() { return 1 } #hidden() {} [Symbol.iterator]() {} }
abstract class Base { abstract run(): void }
interface Props { method(): void }
type Name = string
enum Color { Red }
const enum Fast { A }
namespace Tools { export function helper() {} }
"""
    assert symbols(source) == [
        ("plain", "function"), ("inner", "function"), ("steps", "function"),
        ("Shape", "class"), ("constructor", "method"), ("area", "method"), ("size", "method"),
        ("#hidden", "method"), ("[Symbol.iterator]", "method"),
        ("Base", "class"), ("run", "method"),
        ("Props", "interface"), ("Name", "type"), ("Color", "enum"), ("Fast", "enum"),
        ("helper", "function"),
    ]


def test_a11_1_symbol_shape_matches_the_python_one():
    from graph_gen import _extract_symbols

    python = _extract_symbols(b"def f(a):\n    pass\n", "a.py")[0]
    typescript = ts_graph.extract_symbols(b"\nexport function f(a: string): void {\n}\n", "a.ts")[0]
    assert python.keys() == typescript.keys()
    assert typescript == {"name": "f", "symKind": "function", "span": [2, 3], "signature": "function f(a: string): void"}


def test_a11_1_signatures():
    source = """
export function f<T>(a: T, b?: number): T { return a }
export const g = async (x: string): Promise<void> => {}
export const h = x => x
class C { m(a: string): void {} field = (n: number) => n; data = 1 }
"""
    assert signatures(source) == [
        "function f<T>(a: T, b?: number): T", "function g(x: string): Promise<void>", "function h(x)",
        None, "m(a: string): void", "field(n: number)",
    ]


def test_a11_1_each_overload_counts():
    source = "export function f(a: string): void;\nexport function f(a: number): void;\nexport function f(a: any) {}\n"
    assert symbols(source) == [("f", "function")] * 3


@pytest.mark.parametrize(
    "value",
    [
        "() => 1", "function () {}", "function* () {}", "(() => 1)", "(() => 1) as Handler", "(() => 1) satisfies Handler",
        "cache(async () => 1)", "React.memo(() => null)", "React.memo(forwardRef<A, B>((p, r) => null))",
        "create<State>()((set) => ({}))", "(/* why */ () => null)",
    ],
)
def test_a11_1_exported_constant_with_a_function(value):
    assert symbols(f"export const thing = {value}") == [("thing", "function")]
    assert symbols(f"const thing = {value}") == []


@pytest.mark.parametrize("value", ["withAuth(Page)", "connect(state)(Page)", "styled.div`x`", "styled(Page)<Props>`x`"])
def test_a11_1_exported_component(value):
    assert symbols(f"export const Thing = {value}") == [("Thing", "function")]
    assert symbols(f"export const thing = {value}") == []  # a component starts with a capital letter


@pytest.mark.parametrize("value", ["1", "{ a: () => 1 }", "items.map((x) => x)", "load()", "[() => 1]", "other"])
def test_a11_1_other_constants_are_left_out(value):
    assert symbols(f"export const Thing = {value}") == []


def test_a11_1_constant_exported_by_name():
    source = "const A = () => 1, B = () => 2, C = () => 3, D = () => 4\nexport { A, B as Other }\nexport default memo(C)\n"
    assert symbols(source) == [("A", "function"), ("B", "function"), ("C", "function")]
    assert symbols("const A = () => 1\nexport default A") == [("A", "function")]
    assert symbols("const A = () => 1\nexport = A") == [("A", "function")]
    assert symbols('const A = () => 1\nexport { A } from "./other"') == []  # that is the other file's A


def test_a11_1_nested_constant_is_not_exported():
    assert symbols("function f() { const A = () => 1 }\nexport { A }") == [("f", "function")]


def test_a11_1_default_export_without_a_name():
    assert symbols("export default function () {}") == [("default", "function")]
    assert symbols("export default () => 1") == [("default", "function")]
    assert symbols("export default class { run() {} }") == [("default", "class"), ("run", "method")]
    assert symbols("export default function Page() {}") == [("Page", "function")]
    assert symbols("export default { a: 1 }") == []


def test_a11_1_exported_class_expression():
    assert symbols("export const A = class { run() {} }") == [("A", "class"), ("run", "method")]


def test_a11_1_declaration_file():
    source = """
export declare function load(path: string): void;
export declare const run: (a: string) => void;
export declare const Button: React.FC<Props>;
export declare const Field: ForwardRefExoticComponent<Props>;
export declare const version: string;
export declare const untyped;
declare module "other" { export interface Options {} }
"""
    assert symbols(source, "a.d.ts") == [
        ("load", "function"), ("run", "function"), ("Button", "function"), ("Field", "function"), ("Options", "interface"),
    ]
    assert signatures(source, "a.d.ts")[:3] == ["function load(path: string): void", "function run(a: string): void", None]
    assert ts_graph.is_declaration("types/a.d.ts") and ts_graph.is_declaration("a.d.mts")
    assert not ts_graph.is_declaration("a.ts") and not ts_graph.is_declaration("d.ts")


def test_a11_1_interface_and_object_methods_are_not_class_methods():
    assert symbols("interface A { m(): void }\nconst o = { m() {} }") == [("A", "interface")]


@pytest.mark.parametrize("read", [ts_graph.extract_symbols, ts_graph.imports, ts_graph.references])
def test_a11_1_syntax_error_names_the_file(read):
    with pytest.raises(ts_parse.ParseFailed, match=r"src/bad\.ts.*line 2"):
        read(b"const a = 1;\nfunction (\n", "src/bad.ts")


def test_a11_1_deep_nesting_is_no_crash():
    depth = 3000
    source = ("export const a = " + "memo(" * depth + "() => b()" + ")" * depth).encode()
    assert [s["name"] for s in ts_graph.extract_symbols(source, "a.ts")] == ["a"]
    assert ts_graph.references(source, "a.ts")[-1] == "b"
    assert ts_graph.imports(source, "a.ts") == []


# --- imports and references ------------------------------------------------


def test_a11_1_imports_in_source_order():
    source = """
import a from "./default";
import type { B } from './types';
import "./side-effect";
import c = require("./required");
export { D } from "./named";
export * from "./star.js";
export * as ns from "package";
export type { E } from "@/types";
export const local = 1;
const f = await import("./lazy");
const g = require("./common");
const h = import(/* webpackChunkName: "h" */ `./plain`);
const i = import(`./${name}`);
const j = import(name);
const k = other("./not-an-import");
let l: typeof import("./typed");
"""
    assert ts_graph.imports(source.encode(), "a.ts") == [
        "./default", "./types", "./side-effect", "./required", "./named", "./star.js", "package", "@/types",
        "./lazy", "./common", "./plain", "./typed",
    ]


def test_a11_1_references():
    source = """
class A extends Base<Item> { run() { helper(); this.other(); new Thing(); new ns.Inner() } }
const v = <Card.Body title="x"><Icon /><div /><></></Card.Body>;
const c = Color.Red, d = items.length;
@Injectable class S {}
obj.default(); obj.constructor(); super_();
"""
    found = set(ts_graph.references(source.encode(), "a.tsx"))
    assert found >= {"Base", "Item", "helper", "other", "Thing", "Inner", "Card", "Body", "Icon", "Color", "Injectable", "super_"}
    assert not found & {"div", "items", "length", "Red", "default", "constructor", "title"}


# --- the resolver ----------------------------------------------------------


def config(**options) -> bytes:
    extends = options.pop("extends", None)
    return json.dumps({"compilerOptions": options} | ({"extends": extends} if extends else {})).encode()


@pytest.mark.parametrize(
    ("files", "spec", "expected"),
    [
        (["src/b.ts", "src/b.tsx"], "./b", "src/b.ts"),
        (["src/b.tsx", "src/b.mts"], "./b", "src/b.tsx"),
        (["src/b.mts", "src/b.cts"], "./b", "src/b.mts"),
        (["src/b.cts", "src/b.d.ts"], "./b", "src/b.cts"),
        (["src/b.d.ts", "src/b/index.ts"], "./b", "src/b.d.ts"),
        (["src/b/index.ts", "src/b/index.tsx"], "./b", "src/b/index.ts"),
        (["src/b/index.d.ts"], "./b", "src/b/index.d.ts"),
        (["src/b/index.ts", "src/b.js"], "./b", "src/b/index.ts"),
        (["src/b.js"], "./b", "src/b.js"),
        (["src/b/index.js"], "./b", "src/b/index.js"),
        (["src/b.ts"], "./b.ts", "src/b.ts"),
        (["src/b.test.ts"], "./b.test", "src/b.test.ts"),
        (["src/data.json"], "./data.json", "src/data.json"),
        (["b.ts"], "../b", "b.ts"),
        # a script name means the TypeScript file, unless the script is there
        (["src/b.ts", "src/b.tsx"], "./b.js", "src/b.ts"),
        (["src/b.tsx"], "./b.js", "src/b.tsx"),
        (["src/b.tsx"], "./b.jsx", "src/b.tsx"),
        (["src/b.mts", "src/b.ts"], "./b.mjs", "src/b.mts"),
        (["src/b.cts"], "./b.cjs", "src/b.cts"),
        (["src/b.js", "src/b.ts"], "./b.js", "src/b.js"),
        (["src/b.mjs", "src/b.mts"], "./b.mjs", "src/b.mjs"),
        (["src/b.ts"], "./b.mjs", None),
        # a folder name with a slash or dots never means a file beside the folder
        (["src/b.ts", "src/b/index.ts"], "./b/", "src/b/index.ts"),
        (["src/index.ts", "src.ts"], ".", "src/index.ts"),
        (["src.ts"], "./", None),
        (["index.ts", ".ts"], "..", "index.ts"),
        ([".ts"], "..", None),
        # nothing there, a package, or outside the repository
        (["src/b.ts"], "./c", None),
        (["b.ts", "src/b.ts"], "b", None),
        (["b.ts"], "../../b", None),
        (["b.ts"], "/b", None),
    ],
)
def test_a11_1_resolve_paths(files, spec, expected):
    assert ts_graph.Resolver(files, {}).resolve(spec, "src/a.ts") == expected


def test_a11_1_alias_patterns():
    paths = {
        "@/*": ["./src/*", "./generated/*"], "@/deep/*": ["./deep/*"], "exact": ["./src/one"],
        "*.svg": ["./types/svg"], "bad": "./src/one", "none": [1],
    }
    resolver = ts_graph.Resolver(
        ["src/one.ts", "generated/two.ts", "deep/one.ts", "src/deep/three.ts", "types/svg.d.ts"],
        {"tsconfig.json": config(paths=paths)},
    )
    expected = {
        "@/one": "src/one.ts", "@/two": "generated/two.ts", "@/deep/one": "deep/one.ts", "@/deep/three": None,
        "exact": "src/one.ts", "exact/more": None, "logo.svg": "types/svg.d.ts", "bad": None, "none": None,
        "@/../../outside": None, "react": None,
    }
    assert {spec: resolver.resolve(spec, "src/a.ts") for spec in expected} == expected
    unresolved = [spec for spec in expected if resolver.is_unresolved_alias(spec, "src/a.ts")]
    assert unresolved == ["@/deep/three", "@/../../outside"]
    assert not resolver.is_unresolved_alias("./gone", "src/a.ts")


@pytest.mark.parametrize("patterns", [["@/*", "@/deep/*"], ["@/deep/*", "@/*"]])
def test_a11_1_longest_alias_wins_in_any_order(patterns):
    targets = {"@/*": ["./short/*"], "@/deep/*": ["./long/*"]}
    resolver = ts_graph.Resolver(
        ["short/deep/x.ts", "long/x.ts"], {"tsconfig.json": config(paths={p: targets[p] for p in patterns})}
    )
    assert resolver.resolve("@/deep/x", "a.ts") == "long/x.ts"


def test_a11_1_relative_names_never_use_an_alias():
    resolver = ts_graph.Resolver(["types/gone.ts"], {"tsconfig.json": config(paths={"*": ["./types/*"]})})
    assert resolver.resolve("gone", "src/a.ts") == "types/gone.ts"
    assert resolver.resolve("./gone", "src/a.ts") is None
    assert not resolver.is_unresolved_alias("./gone", "src/a.ts")


def test_a11_1_alias_to_the_top_folder():
    tsconfigs = {"tsconfig.json": config(paths={"~": ["."]})}
    assert ts_graph.Resolver(["index.ts"], tsconfigs).resolve("~", "a.ts") == "index.ts"
    assert ts_graph.Resolver([".ts"], tsconfigs).resolve("~", "a.ts") is None


def test_a11_1_targets_show_where_a_missing_file_would_be():
    resolver = ts_graph.Resolver([], {"tsconfig.json": config(baseUrl="lib", paths={"@c/*": ["../contracts/*"]})})
    assert resolver.targets("@c/user", "src/a.ts") == ["contracts/user", "lib/@c/user"]
    assert resolver.targets("../contracts/user.js", "src/a.ts") == ["contracts/user.js"]
    assert resolver.targets("../../elsewhere", "src/a.ts") == []


def test_a11_1_base_url():
    files = ["src/one.ts", "src/lib/two.ts"]
    resolver = ts_graph.Resolver(files, {"tsconfig.json": config(baseUrl="./src", paths={"#/*": ["lib/*"]})})
    assert resolver.resolve("one", "src/a.ts") == "src/one.ts"
    assert resolver.resolve("#/two", "src/a.ts") == "src/lib/two.ts"  # paths start at baseUrl
    assert not resolver.is_unresolved_alias("react", "src/a.ts")


def test_a11_1_alias_into_node_modules_is_a_package():
    resolver = ts_graph.Resolver([], {"tsconfig.json": config(paths={"react": ["./node_modules/preact/compat"]})})
    assert not resolver.is_unresolved_alias("react", "a.ts")


def test_a11_1_nearest_tsconfig_applies():
    files = ["one.ts", "web/one.ts"]
    resolver = ts_graph.Resolver(
        files, {"tsconfig.json": config(paths={"@/*": ["./*"]}), "web/tsconfig.json": config(paths={"@/*": ["./*"]})}
    )
    assert resolver.resolve("@/one", "a.ts") == "one.ts"
    assert resolver.resolve("@/one", "web/src/deep/a.ts") == "web/one.ts"


def test_a11_1_extends():
    tsconfigs = {
        "web/tsconfig.json": config(extends=["../config/first.json", "../config/second"]),
        "config/first.json": config(baseUrl="../first", paths={"@/*": ["one/*"]}),
        "config/second.json": config(paths={"@/*": ["two/*"]}, extends="./first.json"),
    }
    resolver = ts_graph.Resolver(["first/one/x.ts", "first/two/x.ts"], tsconfigs)
    # The later entry wins, and its paths start at the inherited baseUrl.
    assert resolver.resolve("@/x", "web/a.ts") == "first/two/x.ts"


def test_a11_1_extended_paths_start_at_their_own_file():
    base = config(paths={"@/*": ["./src/*"], "~/*": ["${configDir}/src/*"]})
    tsconfigs = {"web/tsconfig.json": config(extends="../shared/base.json"), "shared/base.json": base}
    resolver = ts_graph.Resolver(["web/src/x.ts", "shared/src/x.ts"], tsconfigs)
    assert resolver.resolve("@/x", "web/a.ts") == "shared/src/x.ts"
    assert resolver.resolve("~/x", "web/a.ts") == "web/src/x.ts"


def test_a11_1_extended_package_is_ignored():
    tsconfigs = {"tsconfig.json": config(extends="config/base.json"), "config/base.json": config(baseUrl=".")}
    assert ts_graph.Resolver(["config/x.ts"], tsconfigs).resolve("x", "a.ts") is None


def test_a11_1_extends_circle_ends():
    tsconfigs = {"tsconfig.json": config(extends="./b.json"), "b.json": config(extends="./tsconfig.json", baseUrl="src")}
    assert ts_graph.Resolver(["src/x.ts"], tsconfigs).resolve("x", "a.ts") == "src/x.ts"


def test_a11_1_paths_outside_the_repository_are_ignored():
    paths = {"@out/*": ["../../shared/*"], "@abs/*": ["/etc/*"], "@/*": ["../../shared/*", "./src/*"]}
    resolver = ts_graph.Resolver(["shared/x.ts", "src/x.ts"], {"tsconfig.json": config(paths=paths)})
    assert resolver.resolve("@/x", "a.ts") == "src/x.ts"
    assert resolver.resolve("@out/x", "a.ts") is None
    assert not resolver.is_unresolved_alias("@out/x", "a.ts")
    assert not resolver.is_unresolved_alias("@abs/x", "a.ts")
    outside = ts_graph.Resolver(["x.ts"], {"tsconfig.json": config(baseUrl="..")})
    assert outside.resolve("x", "a.ts") is None


def test_a11_1_tsconfig_comments_and_strings():
    data = b'\xef\xbb\xbf{ // c\n "compilerOptions": { /* , } */ "paths": { "//x/*": ["./src/*",], "@/*,]": ["./src/*"], } } }'
    resolver = ts_graph.Resolver(["src/a.ts"], {"tsconfig.json": data})
    assert resolver.malformed == []
    assert resolver.resolve("//x/a", "b.ts") == "src/a.ts"
    assert resolver.resolve("@/a,]", "b.ts") == "src/a.ts"


@pytest.mark.parametrize("data", [b"{", b"[]", b"\xff\xfe{", b"[" * 200_000, b'{"a": 1 /* open'],
                         ids=["cut", "list", "not-utf-8", "too-deep", "open-comment"])
def test_a11_1_malformed_tsconfig_is_reported(data):
    resolver = ts_graph.Resolver(["b.ts"], {"tsconfig.json": data})
    assert resolver.malformed == ["tsconfig.json"]
    assert resolver.resolve("./b", "a.ts") == "b.ts"


def test_a11_1_load_tsconfigs(tmp_path):
    root = tmp_path / "repo"
    for rel, data in {
        "tsconfig.json": config(extends=["./config/base", "@tsconfig/node20/tsconfig.json", "../outside.json", "./a\0b"]),
        "config/base.json": config(baseUrl="."),
        "web/src/tsconfig.json": config(),
        "other/tsconfig.json": config(),
        "../outside.json": config(baseUrl="."),
    }.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    found = ts_graph.load_tsconfigs(root, ["web/src/deep/a.ts"])
    assert list(found) == ["config/base.json", "tsconfig.json", "web/src/tsconfig.json"]


@pytest.mark.skipif(os.name == "nt", reason="Windows unverified")
def test_a11_1_linked_tsconfig_outside_the_repository_is_ignored(tmp_path):
    (tmp_path / "outside.json").write_bytes(config(baseUrl="."))
    root = tmp_path / "repo"
    root.mkdir()
    (root / "tsconfig.json").symlink_to(tmp_path / "outside.json")
    assert ts_graph.load_tsconfigs(root, ["a.ts"]) == {}


def test_a11_1_unreadable_tsconfig_is_reported(tmp_path, monkeypatch):
    (tmp_path / "tsconfig.json").write_bytes(config())

    def refuse(self):
        raise PermissionError(self)

    monkeypatch.setattr("pathlib.Path.read_bytes", refuse)
    found = ts_graph.load_tsconfigs(tmp_path, ["a.ts"])
    assert ts_graph.Resolver([], found).malformed == ["tsconfig.json"]


# --- which configuration applies to a file -----------------------------------


def _config(**fields) -> bytes:
    paths = fields.pop("paths", None)
    return json.dumps(fields | ({"compilerOptions": {"paths": paths}} if paths else {})).encode()


def _repository(root, files: dict[str, bytes | str]):
    for rel, data in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_bytes(data if isinstance(data, bytes) else data.encode())
    return root


def _resolver(root, *asking: str) -> ts_graph.Resolver:
    rels = [path.relative_to(root).as_posix() for path in root.rglob("*") if path.is_file()]
    return ts_graph.Resolver(rels, ts_graph.load_tsconfigs(root, asking))


_VITE = {
    "tsconfig.json": '{ "files": [], "references": [{ "path": "./tsconfig.app.json" }, { "path": "./tsconfig.node.json" }] }',
    "tsconfig.app.json": """{
      // as Vite writes it
      "compilerOptions": { "moduleResolution": "bundler", /* Linting */ "strict": true, "paths": { "@/*": ["./src/*"], } },
      "include": ["src"],
    }""",
    "tsconfig.node.json": '{ "compilerOptions": { "paths": { "@/*": ["./scripts/*"] } }, "include": ["vite.config.ts"] }',
    "src/one.ts": "", "scripts/one.ts": "", "scripts/two.ts": "",
}


def test_a11_1_vite_layout_uses_the_project_that_includes_the_file(tmp_path):
    resolver = _resolver(_repository(tmp_path, _VITE), "src/deep/a.test.ts")
    assert resolver.malformed == [] and resolver.missing == []
    assert resolver.resolve_all("@/one", "src/deep/a.test.ts") == ["src/one.ts"]
    assert resolver.resolve_all("@/one", "vite.config.ts") == ["scripts/one.ts"]
    assert resolver.is_unresolved_alias("@/gone", "src/a.ts")
    # No project includes this file, so each one may apply.
    assert resolver.resolve_all("@/one", "tests/a.test.ts") == ["src/one.ts", "scripts/one.ts"]
    assert resolver.resolve("@/one", "tests/a.test.ts") == "src/one.ts"


def test_a11_1_references_to_folders_circles_and_missing_targets(tmp_path):
    resolver = _resolver(_repository(tmp_path, {
        "tsconfig.json": _config(files=[], references=[{"path": "./lib"}, {"path": "gone"}, {"path": "./gone.json"}, {"path": "../out"}, {}, 1]),
        "lib/tsconfig.json": _config(references=[{"path": ".."}], include=["../src/**/*"], paths={"@/*": ["./*"]}),
        "lib/one.ts": "",
    }), "src/a.ts")
    assert resolver.resolve("@/one", "src/a.ts") == "lib/one.ts"
    assert resolver.missing == ["../out/tsconfig.json", "gone.json", "gone/tsconfig.json"]
    assert resolver.is_unexplained("~/one", "src/a.ts")


def test_a11_1_monorepo_with_a_base_configuration(tmp_path):
    root = _repository(tmp_path, {
        "tsconfig.base.json": _config(paths={"@org/ui": ["./packages/ui/src/index.ts"], "@org/ui/*": ["./packages/ui/src/*"]}),
        "tsconfig.json": _config(files=[], references=[{"path": "packages/ui"}, {"path": "packages/web"}]),
        "packages/ui/tsconfig.json": _config(extends="../../tsconfig.base.json", include=["src"]),
        "packages/web/tsconfig.json": _config(extends=["../../tsconfig.base.json"], include=["src"]),
        "packages/ui/src/index.ts": "", "packages/ui/src/button.ts": "",
    })
    resolver = _resolver(root, "packages/web/src/a.ts", "packages/web/tests/a.test.ts", "tools/x.ts")
    for rel in ("packages/web/src/a.ts", "packages/web/tests/a.test.ts", "tools/x.ts"):
        assert resolver.resolve("@org/ui", rel) == "packages/ui/src/index.ts"
        assert resolver.resolve("@org/ui/button", rel) == "packages/ui/src/button.ts"
        assert resolver.is_unresolved_alias("@org/ui/gone", rel)
    # Only a base file at the top, as Nx has it.
    (root / "tsconfig.json").unlink()
    assert _resolver(root, "tools/x.ts").resolve("@org/ui", "tools/x.ts") == "packages/ui/src/index.ts"


def test_a11_1_a_configuration_beside_the_nearest_one_counts(tmp_path):
    root = _repository(tmp_path, {
        "tsconfig.json": _config(include=["src"], exclude=["**/*.test.ts"]),
        "tsconfig.test.json": _config(extends="./tsconfig.json", exclude=[], paths={"@/*": ["./src/*"]}),
        "src/one.ts": "",
    })
    assert _resolver(root, "src/a.test.ts").resolve("@/one", "src/a.test.ts") == "src/one.ts"


def test_a11_1_a_base_file_beside_the_projects_does_not_hide_them(tmp_path):
    # It has no `include`, so by the letter it includes every file.
    root = _repository(tmp_path, {**_VITE, "tsconfig.base.json": "{}"})
    assert _resolver(root, "tests/a.test.ts").resolve_all("@/one", "tests/a.test.ts") == ["src/one.ts", "scripts/one.ts"]


def test_a11_1_a_file_that_the_nearest_project_leaves_out_may_belong_to_one_above(tmp_path):
    root = _repository(tmp_path, {
        "tsconfig.json": _config(include=["web/tests"], paths={"@/*": ["./web/src/*"], "~/*": ["./web/*"]}),
        "web/tsconfig.json": _config(include=["src"], paths={"~/*": ["./src/*"]}),
        "web/src/one.ts": "", "web/one.ts": "",
    })
    resolver = _resolver(root, "web/tests/a.test.ts", "web/other/a.ts")
    assert resolver.resolve_all("@/one", "web/tests/a.test.ts") == ["web/src/one.ts"]
    assert resolver.resolve_all("~/one", "web/tests/a.test.ts") == ["web/one.ts"]
    # Included nowhere: the nearest configuration that knows the name decides.
    assert resolver.resolve_all("~/one", "web/other/a.ts") == ["web/src/one.ts"]
    assert resolver.resolve_all("@/one", "web/other/a.ts") == ["web/src/one.ts"]


@pytest.mark.parametrize(("fields", "included"), [
    ({}, True), ({"include": ["src"]}, True), ({"include": ["./src/"]}, True), ({"include": ["src/**/*"]}, True),
    ({"include": ["src/**"]}, True), ({"include": ["**/*.ts"]}, True), ({"include": ["src/*/a.test.t?"]}, True),
    ({"include": ["${configDir}/src"]}, True), ({"files": ["src/deep/a.test.ts"]}, True), ({"files": ["./src/deep/a.test.ts"], "include": []}, True),
    ({"files": ["src/deep/a.test.ts"], "exclude": ["src"]}, True),
    ({"files": []}, False), ({"include": []}, False), ({"include": ["src/*"]}, False), ({"include": ["src/**/*.tsx"]}, False),
    ({"include": ["src/deep/aXtest.ts", "sr", "deep"]}, False), ({"include": ["../src"]}, False),
    ({"exclude": ["src"]}, False), ({"exclude": ["**/*.test.ts"]}, False), ({"exclude": ["src/**"]}, False), ({"exclude": ["**/deep"]}, False),
    ({"exclude": ["node_modules", "sr", "a.test.ts"]}, True),
])
def test_a11_1_which_files_a_project_includes(fields, included):
    configs = {
        "tsconfig.json": _config(files=[], references=[{"path": "./tsconfig.it.json"}, {"path": "./tsconfig.all.json"}]),
        "tsconfig.it.json": _config(paths={"@": ["./other"]}, **fields), "tsconfig.all.json": _config(paths={"@": ["./all"]}),
    }
    found = ts_graph.Resolver(["all.ts", "other.ts"], configs).resolve_all("@", "src/deep/a.test.ts")
    assert found == (["other.ts", "all.ts"] if included else ["all.ts"])


def test_a11_1_include_is_inherited_and_starts_at_its_own_file():
    configs = {
        "tsconfig.json": _config(files=[], references=[{"path": "./tsconfig.it.json"}, {"path": "./tsconfig.all.json"}]),
        "tsconfig.it.json": _config(extends="./config/base.json", paths={"@": ["./one"]}),
        "config/base.json": _config(include=["../src"], exclude=["../src/x"]),
        "tsconfig.all.json": _config(paths={"@": ["./all"]}),
    }
    resolver = ts_graph.Resolver(["one.ts", "all.ts"], configs)
    assert resolver.resolve("@", "src/a.ts") == "one.ts"
    assert resolver.resolve("@", "src/x/a.ts") == resolver.resolve("@", "lib/a.ts") == "all.ts"


# --- configurations that cannot be read ----------------------------------------

_PACKAGE = json.dumps({
    "name": "me", "dependencies": {"react": "19", "@scope/kit": "1"}, "devDependencies": {"vitest": "3", "@types/estree": "1", "@types/a__b": "1"},
    "peerDependencies": {"peer": "1"}, "optionalDependencies": {"maybe": "1"},
})
_KNOWN = [
    "react", "react/jsx-runtime", "@scope/kit", "@scope/kit/deep/er", "vitest", "estree", "@a/b", "peer", "maybe",
    "fs", "node:fs", "node:test", "fs/promises", "./gone", "../gone",
]
_UNKNOWN = ["@/one", "~/one", "#one", "$lib/one", "one", "@scope/other", "reactive", "util/one", "/one", "me/one"]


@pytest.mark.parametrize(("files", "missing"), [
    ({"tsconfig.json": _config(extends="@org/config/base.json")}, ["node_modules/@org/config/base.json"]),
    ({"tsconfig.json": _config(extends="./gone")}, ["gone.json"]),
    ({"tsconfig.json": _config(extends=["./here.json", "../gone.json"]), "here.json": "{}"}, ["../gone.json"]),
    ({"tsconfig.json": _config(files=[], references=[{"path": "./tsconfig.app.json"}])}, ["tsconfig.app.json"]),
    ({"tsconfig.json": _config(extends="./here.json"), "here.json": "{"}, []),
    ({"tsconfig.json": "{"}, []),
])
def test_a11_1_unreadable_configuration_leaves_only_known_packages_explained(tmp_path, files, missing):
    resolver = _resolver(_repository(tmp_path, {**files, "package.json": _PACKAGE}), "src/a.ts")
    assert resolver.missing == missing
    assert bool(resolver.malformed) == (not missing)
    assert [spec for spec in _KNOWN + _UNKNOWN if resolver.is_unexplained(spec, "src/a.ts")] == _UNKNOWN


def test_a11_1_readable_configurations_leave_nothing_unexplained(tmp_path):
    root = _repository(tmp_path, {**_VITE, "package.json": _PACKAGE})
    resolver = _resolver(root, "src/a.ts")
    assert not [spec for spec in _KNOWN + _UNKNOWN if resolver.is_unexplained(spec, "src/a.ts")]


def test_a11_1_package_json_of_every_folder_above_counts(tmp_path):
    root = _repository(tmp_path, {
        "tsconfig.json": _config(extends="gone"), "package.json": _PACKAGE,
        "web/package.json": '{"dependencies": {"zod": "4"}}', "other/package.json": '{"dependencies": {"left": "1"}}', "bad/package.json": "{",
    })
    resolver = _resolver(root, "web/src/a.ts", "bad/a.ts")
    assert [s for s in ("react", "zod", "left") if resolver.is_unexplained(s, "web/src/a.ts")] == ["left"]
    assert resolver.malformed == []  # only configurations are listed there
    assert resolver.is_unexplained("zod", "bad/a.ts") and not resolver.is_unexplained("react", "bad/a.ts")


def test_a11_1_what_a_missing_configuration_cannot_change_stays_known():
    own = config(extends="gone", baseUrl=".", paths={"@/*": ["./src/*"], "kit": ["./node_modules/kit"]})
    resolver = ts_graph.Resolver(["src/one.ts"], {"tsconfig.json": own})
    assert resolver.missing == ["node_modules/gone"]
    assert not resolver.is_unexplained("lodash", "a.ts")
    assert resolver.is_unresolved_alias("@/gone", "a.ts") and not resolver.is_unexplained("@/gone", "a.ts")
    # Without a baseUrl of its own, the missing file may move the start of the paths.
    moved = config(extends="gone", paths={"@/*": ["./src/*"], "kit": ["./node_modules/kit"]})
    resolver = ts_graph.Resolver(["src/one.ts"], {"tsconfig.json": moved})
    assert [s for s in ("@/one", "@/gone", "kit", "lodash") if resolver.is_unexplained(s, "a.ts")] == ["@/gone", "lodash"]


@pytest.mark.parametrize(("extends", "place"), [
    ("@org/config/base.json", "node_modules/@org/config/base.json"), ("@org/config/base", "node_modules/@org/config/base.json"),
    ("@org/config", "node_modules/@org/config/tsconfig.json"), ("@org/config", "web/node_modules/@org/config/tsconfig.json"),
])
def test_a11_1_extends_an_installed_package(tmp_path, extends, place):
    root = _repository(tmp_path, {
        "web/tsconfig.json": _config(extends=extends), place: _config(paths={"@/*": ["${configDir}/src/*"]}), "web/src/one.ts": "",
    })
    resolver = _resolver(root, "web/a.ts")
    assert resolver.missing == [] and resolver.resolve("@/one", "web/a.ts") == "web/src/one.ts"
    assert not resolver.is_unexplained("lodash", "web/a.ts")


@pytest.mark.skipif(os.name == "nt", reason="Windows unverified")
def test_a11_1_an_installed_package_may_be_a_link(tmp_path):
    # package managers link workspace packages, and Kata links the installed packages into a worktree
    _repository(tmp_path, {"store/config/base.json": _config(paths={"@/*": ["${configDir}/src/*"], "~/*": ["./src/*"]})})
    root = _repository(tmp_path / "repo", {"tsconfig.json": _config(extends="config/base.json"), "src/one.ts": ""})
    (root / "node_modules").mkdir()
    (root / "node_modules" / "config").symlink_to(tmp_path / "store" / "config", target_is_directory=True)
    resolver = _resolver(root, "a.ts")
    assert resolver.missing == [] and resolver.resolve("@/one", "a.ts") == "src/one.ts"
    # Where a path of the package starts depends on the real place of the package, so it is unknown.
    assert resolver.is_unexplained("~/one", "a.ts")


def test_a11_1_a_name_only_another_project_knows_is_not_taken_for_a_package(tmp_path):
    # Without `"files": []` the top project includes the tests by default, but only the app project has the alias.
    root = _repository(tmp_path, {
        **_VITE, "tsconfig.json": _config(references=[{"path": "./tsconfig.app.json"}, {"path": "./tsconfig.lib.json"}]),
        "tsconfig.lib.json": _config(extends="gone", include=["lib"], paths={"lib/*": ["./src/*"]}),
    })
    resolver = _resolver(root, "tests/a.test.ts")
    assert resolver.resolve_all("@/one", "tests/a.test.ts") == ["src/one.ts", "scripts/one.ts"]
    assert resolver.is_unresolved_alias("@/gone", "tests/a.test.ts")
    # What the project of the file knows is not asked elsewhere, and what is missing elsewhere does not matter.
    assert resolver.resolve_all("@/two", "src/a.ts") == [] and resolver.is_unresolved_alias("@/two", "src/a.ts")
    assert resolver.missing == ["node_modules/gone"] and not resolver.is_unexplained("lodash", "src/a.ts")


@pytest.mark.parametrize("configs", [
    # A base file beside the projects includes everything by default, but does not decide.
    {"tsconfig.json": _config(include=["src"], extends="gone"), "tsconfig.base.json": b"{}"},
    # The missing file may say what the first project includes.
    {
        "tsconfig.json": _config(files=[], references=[{"path": "./tsconfig.it.json"}, {"path": "./tsconfig.all.json"}]),
        "tsconfig.it.json": _config(files=[], extends="gone"), "tsconfig.all.json": b"{}",
    },
    # A baseUrl of a package starts at the real folder of that package.
    {"tsconfig.json": _config(extends="config"), "node_modules/config/tsconfig.json": config(baseUrl="..")},
])
def test_a11_1_an_unread_part_that_may_apply_leaves_names_unexplained(configs):
    assert ts_graph.Resolver([], configs).is_unexplained("@/one", "tests/a.test.ts")

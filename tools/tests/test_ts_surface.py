"""Tests for ts_surface.py: the TypeScript surface of a contract, imports and test-file names (A11.3, DESIGN L42)."""

from __future__ import annotations

from pathlib import Path

import pytest

import ts_parse
import ts_surface

SAMPLES = Path(__file__).resolve().parent / "fixtures" / "ts" / "contracts"


@pytest.fixture
def surface(tmp_path):
    """``surface(index, rel=source, ...)`` -> the items of a contract with these files."""
    count = iter(range(1000))

    def build(index: str, files: dict[str, str] | None = None) -> list[str]:
        root = tmp_path / str(next(count))
        for rel, source in {"index.ts": index, **(files or {})}.items():
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_bytes(source.encode("utf-8"))
        return ts_surface.surface_items(root)

    return build


# --- every form of export --------------------------------------------------

FORMS = {
    # declarations
    "export function f(a: string, b?: number): void {}": ["export f = function f ( a : string , b ? : number ) : void"],
    "export async function* f<T>(...a: T[]): AsyncGenerator<T> {}":
        ["export f = function f < T > ( ... a : T [ ] ) : AsyncGenerator < T >"],
    "export function f(x: unknown): asserts x is string {}": ["export f = function f ( x : unknown ) : asserts x is string"],
    "export const a: string = 'x', b: number = 1;": ["export a = const a : string", "export b = const b : number"],
    "export let a!: string;": ["export a = let a : string"],
    "export var a: string;": ["export a = var a : string"],
    "export const f = async (a: string): Promise<void> => {};": ["export f = const f = ( a : string ) : Promise < void > =>"],
    "export const f = (a: string): number => 1;": ["export f = const f = ( a : string ) : number =>"],
    "export const f = (function g(a: string): void {});": ["export f = const f = function g ( a : string ) : void"],
    "export const f = function* (): G {};": ["export f = const f = function ( ) : G"],
    "export const C = class { a: string };": ["export C = const C = class { a : string ; }"],
    "export const { a, b: c, ...rest }: X = y;": [
        "export a = const { a , b : c , ... rest } : X", "export c = const { a , b : c , ... rest } : X",
        "export rest = const { a , b : c , ... rest } : X",
    ],
    "export const [a, { b = 1 }, , c = 2]: X = y;": [
        "export a = const [ a , { b = 1 } , , c = 2 ] : X", "export b = const [ a , { b = 1 } , , c = 2 ] : X",
        "export c = const [ a , { b = 1 } , , c = 2 ] : X",
    ],
    "const k: unique symbol = 1; export const { [k]: a, b = c, d: { e = f } = g }: X = y;": [
        "export a = const { [ k ] : a , b = c , d : { e = f } = g } : X", "export b = const { [ k ] : a , b = c , d : { e = f } = g } : X",
        "export e = const { [ k ] : a , b = c , d : { e = f } = g } : X", "local k = const k : unique symbol",
    ],
    "export interface I extends A, B<C> { a: string, m?(): void; new (): I; [k: string]: any }":
        ["export I = interface I extends A , B < C > { a : string ; m ? ( ) : void ; new ( ) : I ; [ k : string ] : any ; }"],
    "export type T<A = 1> = { readonly [K in keyof A]?: A[K] };":
        ["export T = type T < A = 1 > = { readonly [ K in keyof A ] ?: A [ K ] ; }"],
    "export enum E { A, B = 2, 'c d' = 'x' }": ['export E = enum E { A , B = 2 , "c d" = "x" }'],
    "export const enum E { A = 1 << 0 }": ["export E = const enum E { A = 1 << 0 }"],
    "export class C<T> extends B<T> implements I { a: T }": ["export C = class C < T > extends B < T > implements I { a : T ; }"],
    "@A() export class C {}": ["export C = @ A ( ) class C { }"],
    "export @A() class C {}": ["export C = @ A ( ) class C { }"],
    "@A() export default class {}": ["export default = @ A ( ) class { }"],
    "export abstract class C { protected abstract m(): void }": ["export C = abstract class C { protected abstract m ( ) : void ; }"],
    "export namespace N { export const a: string = ''; const hidden = 1 }":
        ["export N = namespace N { export a = const a : string ; }"],
    "export module N.M { export type A = 1 }": ["export N = namespace N.M { export A = type A = 1 ; }"],
    "export import A = N.B;": ["export A = import A = N . B"],
    # `declare` says nothing about the types: a provider replaces it by the real thing
    "export declare function f(a: string): void;": ["export f = function f ( a : string ) : void"],
    "export declare const a: string, b: number;": ["export a = const a : string", "export b = const b : number"],
    "export declare class C { a: string; m(): void }": ["export C = class C { a : string ; m ( ) : void ; }"],
    "export declare enum E { A }": ["export E = enum E { A }"],
    "export declare type T = 1;": ["export T = type T = 1"],
    "export declare interface I { a: 1 }": ["export I = interface I { a : 1 ; }"],
    "export declare namespace N { interface A {} function f(): void; const a: 1 }":
        ["export N = namespace N { export A = interface A { } ; export a = const a : 1 ; export f = function f ( ) : void ; }"],
    "export declare namespace N { const a: 1; const b: 2; export { a } }": ["export N = namespace N { export a = const a : 1 ; }"],
    "export declare namespace N { namespace M { const a: 1 } }": ["export N = namespace N { export M = namespace M { export a = const a : 1 ; } ; }"],
    "const a: 1 = 1; declare namespace N { export { a } } export { N };": ["export N = namespace N { export a = const a : 1 ; }"],
    # default
    "export default function (a: string): void {}": ["export default = function ( a : string ) : void"],
    "export default function f(a: string): void {}": ["export default = function f ( a : string ) : void"],
    "export default (a: string): void => {}": ["export default = ( a : string ) : void =>"],
    "export default class { a: string }": ["export default = class { a : string ; }"],
    "export default class C extends B<string> { }": ["export default = class C extends B < string > { }"],
    "export default abstract class C { }": ["export default = abstract class C { }"],
    "export default interface I { a: 1 }": ["export default = interface I { a : 1 ; }"],
    "const a: string = ''; export default a;": ["export default = const a : string"],
    # lists
    "const a: string = ''; function f(): void {} export { a, f as g, a as default, a as 'x y' };": [
        "export default = const a : string", "export g = function f ( ) : void", "export a = const a : string",
        "export x y = const a : string",
    ],
    "class C {} type T = 1; export { type C, T }; export type { T as U };":
        ["export C = type-only class C { }", "export T = type T = 1", "export U = type-only type T = 1"],
    "import { x as y, type z } from 'p'; export { y, z };": ['export y = x from "p"', 'export z = type-only z from "p"'],
    "import * as ns from 'p'; import d from 'p'; export { ns, d };": ['export ns = * from "p"', 'export d = default from "p"'],
    "import type T from 'p'; import r = require('q'); export { T, r };": ['export T = type-only default from "p"', 'export r = = from "q"'],
    # re-exports of a package keep their own text
    "export { a, b as c, type D, default as e } from 'p';":
        ['export a = a from "p"', 'export c = b from "p"', 'export D = type-only D from "p"', 'export e = default from "p"'],
    "export type { a } from 'p';": ['export a = type-only a from "p"'],
    "export { default } from 'p';": ['export default = default from "p"'],
    "export * from 'p';": ['export * from "p"'],
    "export * as ns from 'p';": ['export ns = * from "p"'],
    # the CommonJS forms
    "function f(): void {} export = f;": ["export = = function f ( ) : void"],
    "export as namespace Foo; export const a: 1 = 1;": ["export as namespace Foo", "export a = const a : 1"],
    # these apply everywhere, exported or not
    "export {}; declare global { interface Window { a: string } }":
        ["declare global { export Window = interface Window { a : string ; } ; }"],
    "export {}; declare module 'p' { export const a: string; }": ['declare module "p" { export a = const a : string ; }'],
    "export {}; declare module '*.svg';": ['declare module "*.svg"'],
    "export {}; declare module 'p' { import X from 'q'; export = X; }": ['declare module "p" { export = = default from "q" ; }'],
}


@pytest.mark.parametrize("source", FORMS)
def test_a11_3_every_export_form(surface, source):
    assert surface(source) == sorted(f"index.ts::{line}" for line in FORMS[source])


@pytest.mark.parametrize("source", [
    "export type * from './a';", "export type * as q from './a';", "export import fs = require('fs');",
    "export { d } from './x.json' with { type: 'json' };", "export type T<in out A> = A;",
    "export default abstract class { }", "export class C { abstract accessor x: string }",
])
def test_a11_3_syntax_that_the_grammar_does_not_know_fails_with_the_file(surface, source):
    with pytest.raises(ts_parse.ParseFailed, match=r"^index\.ts: .*line 1"):
        surface(source)


def test_a11_3_an_unknown_export_form_fails_by_name(surface, monkeypatch):
    monkeypatch.setattr(ts_surface, "_AS_WRITTEN", ())
    with pytest.raises(ValueError, match=r"index\.ts, line 2: .*interface_declaration"):
        surface("\nexport interface I {}")


def test_a11_3_an_unknown_class_member_fails_by_name(surface, monkeypatch):
    monkeypatch.setattr(ts_surface, "_METHODS", ())
    with pytest.raises(ValueError, match="index.ts: C: .*method_definition"):
        surface("export class C { m(): void {} }")


# --- what has to be written ------------------------------------------------


@pytest.mark.parametrize(("source", "named"), [
    ("export function f(a: string) {}", "index.ts: f, its result"),
    ("export function f(a): void {}", "index.ts: f, parameter 'a'"),
    ("export function f(a = 1): void {}", "index.ts: f, parameter 'a = 1'"),
    ("export const f = (a: string) => a;", "index.ts: f, its result"),
    ("export const f = a => a;", "index.ts: f, parameter 'a'"),
    ("export const f = function (a: string) {};", "index.ts: f, its result"),
    ("export const limit = 5;", "index.ts: limit has"),
    ("export const o = { a: 1 } as const;", "index.ts: o has"),
    ("export const o = {} satisfies T;", "index.ts: o has"),
    ("export const h = wrap((a: string): void => {});", "index.ts: h has"),
    ("export let a: string, b;", "index.ts: b has"),
    ("export const { a, b } = c;", "index.ts: a has"),
    ("export declare let a;", "index.ts: a has"),
    ("const a = 1; export { a as b };", "index.ts: a has"),
    ("const a = 1; export default a;", "index.ts: a has"),
    ("export default { a: 1 };", "index.ts: the default export has"),
    ("export default (a: string) => a;", "index.ts: the default export, its result"),
    ("export = { a: 1 };", "index.ts: the exported value has"),
    ("export default function () {}", "index.ts: the default export, its result"),
    ("export class C { a = 1 }", "index.ts: C.a has"),
    ("export class C { protected static a = 1 }", "index.ts: C.a has"),
    ("export class C { a = (b: string) => b }", "index.ts: C.a, its result"),
    ("export class C { m(a: string) {} }", "index.ts: C.m, its result"),
    ("export class C { m(a): void {} }", "index.ts: C.m, parameter 'a'"),
    ("export class C { get a() { return 1 } }", "index.ts: C.a, its result"),
    ("export class C { set a(v) {} }", "index.ts: C.a, parameter 'v'"),
    ("export class C { constructor(private a = 1) {} }", "index.ts: C.constructor, parameter 'private a = 1'"),
    ("export class C { static constructor() {} }", "index.ts: C.constructor, its result"),
    ("export namespace N { export const a = 1 }", "index.ts: a has"),
    ("const o = { a: 1 }; export type T = typeof o;", "index.ts: o has"),
    ("const k = 'a'; export interface I { [k]: string }", "index.ts: k has"),
    ("function mixin(b: B) {} export class C extends mixin(B) {}", "index.ts: mixin, its result"),
    ("const BASE = 1; export enum E { A = BASE }", "index.ts: BASE has"),
    ("export function f(): void {} f.version = '1';", "index.ts: f: 'f.version' is set outside"),
    ("export const f = (): void => {}; f['a'] = 1;", "index.ts: f: .* is set outside"),
])
def test_a11_3_an_untyped_export_is_named(surface, source, named):
    with pytest.raises(ValueError, match=named):
        surface(source)


def test_a11_3_a_property_set_on_a_typed_constant_is_fine(surface):
    assert surface("export const f: FC<P> = () => null; f.displayName = 'F'; other.a = 1;") == ["index.ts::export f = const f : FC < P >"]


def test_a11_3_code_that_is_not_exported_needs_no_types(surface):
    source = "const a = 1; function g(x) { return x } class B { c = 2 } export const f: number = g(a); if (f) { g(2) }"
    assert surface(source) == ["index.ts::export f = const f : number"]


# --- classes ---------------------------------------------------------------


def test_a11_3_every_class_member(surface):
    [item] = surface("""
@Injectable({ in: "root" })
export class C {
  @Input() a: string; b?: number = 1; c!: string; static readonly d: string = "x"; declare e: string; accessor f: string;
  protected g: string; public h: string; override i(): void {} [k: string]: any; "j-k": 1; 12: string;
  constructor(@Inject(X) private readonly l: L, public m: M = make()) { super() }
  @On("click", ["$event"]) n(@Arg() e: E): void {} async *o(): G {} [Symbol.iterator](): It {} p?(): void;
  get q(): string { return "" } set q(v: string) {} r = (a: string): void => {}; s = class { a: 1 };
  static { boot() }
}""")
    members = item.removeprefix('index.ts::export C = @ Injectable ( { in : "root" } ) class C { ').removesuffix(" ; }").split(" ; ")
    assert members == [
        "@ Input ( ) a : string", "b ? : number", "c ! : string", "static readonly d : string", "declare e : string",
        "accessor f : string", "protected g : string", "public h : string", "override i ( ) : void",
        "[ k : string ] : any", '"j-k" : 1', "12 : string",
        "constructor ( @ Inject ( X ) private readonly l : L , public m : M = make ( ) )",
        '@ On ( "click" , [ "$event" ] )', "n ( @ Arg ( ) e : E ) : void", "o ( ) : G", "[ Symbol . iterator ] ( ) : It",
        "p ? ( ) : void", "get q ( ) : string", "set q ( v : string )", "r = ( a : string ) : void =>", "s = class { a : 1", "}",
    ]


def test_a11_3_private_members_count_by_name_only(surface):
    before = surface("export class C { private a: string; private static b(): void {} #c = 1; private constructor() {} }")
    assert before == ["index.ts::export C = class C { private a ; private static b ; #private ; private constructor ( ) ; }"]
    filled = "export class C { private a = 5; private static b(x: number): number { return x } #c = 2; @Log() #d() {} @Log() private a2; private constructor() { } }"
    assert surface(filled.replace("private a2; ", "")) != before
    assert surface(filled.replace("@Log() private a2;", "@Log() #a2;")) == before
    assert surface(filled) != before


def test_a11_3_the_implementation_behind_overloads_is_left_out(surface):
    source = """
export function f(a: string): void; export function f(a: number): string; export function f(a) { return a }
export class C { m(a: string): void; m(a: number): void; m(a) {} static m(b: B): void {} private n(a: 1): void; private n(a) {} }"""
    assert surface(source) == [
        "index.ts::export C = class C { m ( a : string ) : void ; m ( a : number ) : void ; static m ( b : B ) : void ; private n ; }",
        "index.ts::export f = function f ( a : string ) : void\nfunction f ( a : number ) : string",
    ]


def test_a11_3_a_generator_behind_overloads_is_left_out(surface):
    assert surface("export function f(a: 1): G; export function* f(a) {}") == ["index.ts::export f = function f ( a : 1 ) : G"]


def test_a11_3_the_order_of_overloads_counts(surface):
    one, two = "export function f(a: string): 1;", "export function f(a: any): 2;"
    assert surface(one + two) != surface(two + one)


# --- types that an export uses ---------------------------------------------


def test_a11_3_unexported_types_that_an_export_uses_count(surface):
    items = surface("""
type Unused = 1; interface Deep { a: 1 } interface Options { deep: Deep } class Base { x: string } const key: unique symbol = Symbol();
namespace N { export type Inner = 1 } type Bound = 2; const sample: Deep = { a: 1 }; type Default = 3; enum Other { Z }
export function f<T extends Bound = Default>(o: Options, d: N.Inner, s: typeof sample): void {}
export class C extends Base { [key]: string }
export enum E { A = 1, B = A | Other.Z }
""")
    assert [item for item in items if "::local" in item] == [
        "index.ts::local Base = class Base { x : string ; }", "index.ts::local Bound = type Bound = 2",
        "index.ts::local Deep = interface Deep { a : 1 ; }", "index.ts::local Default = type Default = 3",
        "index.ts::local N = namespace N { export Inner = type Inner = 1 ; }",
        "index.ts::local Options = interface Options { deep : Deep ; }", "index.ts::local Other = enum Other { Z }",
        "index.ts::local key = const key : unique symbol", "index.ts::local sample = const sample : Deep",
    ]


def test_a11_3_names_in_values_and_parameters_are_not_types(surface):
    source = """
const a = 1, b = 2, c = 3, A = 4; type Hidden = 1;
export function f(a: string, x: number = b as Hidden, { y = c as Hidden }: P = { y: c }): a is string { const z: Hidden = 1 }
export class C extends B<(a: string) => void> { @Dec<Hidden>({ [b]: 1 }) x: string = c as Hidden; private h: Hidden; m(): void { a } }
export const g = (a: string): void => { b }, h = (): string => a as Hidden, i: number = b as Hidden;
export enum E { A = 1, B = A }
"""
    assert not [item for item in surface(source) if "::local" in item]


def test_a11_3_types_are_found_from_every_place(surface):
    for source in (
        "export default (a: H): void => {};", "export type X = Array<H>;", "export let x: H;", "export const f = (): H => 1;",
        "export class C { constructor(private a: H) {} }", "export class C implements H {}", "export function f<T = H>(): void {}",
        "export class C { #a: 1; protected b?: H }", "export interface I extends H {}", "export {}; declare global { var a: H }",
    ):
        assert "index.ts::local H = type H = 1" in surface(f"type H = 1; {source}"), source
    assert "index.ts::local N = namespace N { export T = type T = 1 ; }" in surface("namespace N { export type T = 1 } export import A = N.T;")


def test_a11_3_an_import_that_an_export_uses_counts(surface):
    files = {"types.ts": "export interface A { a: 1 } export interface B { b: 1 }"}
    first = surface("import { A as T, B } from './types'; import type { Z } from 'zod'; export type X = T | Z;", files)
    assert 'index.ts::import T = interface A { a : 1 ; }' in first
    assert 'index.ts::import Z = Z from "zod"' in first
    assert not any("import B" in item for item in first)
    assert surface("import { B as T } from './types'; import type { Z } from 'zod'; export type X = T | Z;", files) != first


def test_a11_3_an_import_inside_a_type_counts(surface):
    files = {"types.ts": "export interface A { a: 1 }"}
    items = surface("export type X = typeof import('./types'); export type Y = import('zod').Z;", files)
    assert 'index.ts::import("./types") = { A = interface A { a : 1 ; } ; }' in items
    assert 'index.ts::import("zod") = * from "zod"' in items


def test_a11_3_names_in_a_namespace_are_found_outside_it(surface):
    items = surface("""
type Outer = 1; type Same = 2;
export namespace N { type Same = 3; type Inner = 4; const hidden = 5; export function f(a: Outer, b: Same, c: Inner): void {} }""")
    assert items == [
        "index.ts::export N = namespace N { export f = function f ( a : Outer , b : Same , c : Inner ) : void ; "
        "local Inner = type Inner = 4 ; local Same = type Same = 3 ; }",
        "index.ts::local Outer = type Outer = 1",
    ]


def test_a11_3_merged_declarations_are_all_shown(surface):
    [item] = surface("interface A { a: 1 } interface A { b: 2 } const A: A = make(); namespace A { export type T = 3 } export { A };")
    for part in ("{ a : 1 ; }", "{ b : 2 ; }", "const A : A", "namespace A { export T = type T = 3 ; }"):
        assert part in item
    items = surface("export default function f(): void {} export default interface I { a: 1 }")
    assert items == ["index.ts::export default = function f ( ) : void\ninterface I { a : 1 ; }"]


# --- files of the contract -------------------------------------------------


def test_a11_3_a_re_export_carries_the_surface_of_its_target(surface):
    files = {
        "a.ts": "export * from './deep/b'; export interface A { a: 1 } export default class D {}",
        "deep/b.ts": "export const b: string = ''; export { A } from '../a';", "all.ts": "export * from './a';",
    }
    items = surface("export { A, default as D, b } from './a'; export * from './a.js'; export * as all from './deep/b';", files)
    assert [item for item in items if item.startswith("index.ts")] == [
        "index.ts::export A = interface A { a : 1 ; }", "index.ts::export D = class D { }",
        "index.ts::export all = { A = interface A { a : 1 ; } ; b = const b : string ; }", "index.ts::export b = const b : string",
    ]


def test_a11_3_a_namespace_of_an_export_star_has_no_default(surface):
    files = {"a.ts": "export * from './b';", "b.ts": "export const b: 1 = 1; export default class {}"}
    assert "index.ts::export ns = { b = const b : 1 ; }" in surface("export * as ns from './a';", files)


def test_a11_3_export_star_leaves_out_the_default_and_own_names(surface):
    files = {"a.ts": "export const x: 1 = 1; export const y: 1 = 1; export default class {}"}
    items = surface("export * from './a'; export const x: 2 = 2;", files)
    assert [item for item in items if item.startswith("index.ts")] == ["index.ts::export x = const x : 2", "index.ts::export y = const y : 1"]


def test_a11_3_files_that_export_each_other(surface):
    files = {
        "a.ts": "export * from './b'; export * from './c'; export const a: 1 = 1; export * as self from './a';",
        "b.ts": "export * from './a'; export const b: 1 = 1;", "c.ts": "export * from 'zod'; export const c: 1 = 1;",
    }
    items = surface("export { a, b, c, object, self } from './b';", files)
    index = [item.removeprefix("index.ts::export ") for item in items if item.startswith("index.ts")]
    assert index[:4] == ["a = const a : 1", "b = const b : 1", "c = const c : 1", 'object = object in * from "zod"']
    assert index[4].startswith('self = { * from "zod" ; a = const a : 1 ;') and 'self = * from "a.ts"' in index[4]
    with pytest.raises(ValueError, match="'x' leads back to itself"):
        surface("export { x } from './a';", {"a.ts": "export { x } from './index';"})


def test_a11_3_export_assignment_is_followed(surface):
    files = {"a.ts": "declare namespace A { const x: 1 } export = A;"}
    items = surface("import r = require('./a'); import d, { x } from './a'; export { r, d, x };", files)
    whole = "namespace A { export x = const x : 1 ; }"
    assert items[1:] == [f"index.ts::export d = {whole}", f"index.ts::export r = {whole}", f"index.ts::export x = x of {whole}"]
    assert surface("import r = require('./a'); export { r };", {"a.ts": "export const q: 1 = 1;"})[1] == "index.ts::export r = { q = const q : 1 ; }"


@pytest.mark.parametrize(("source", "message"), [
    ("export { nope } from './a';", "a.ts: does not export 'nope'"),
    ("export { default } from './star';", "star.ts: does not export 'default'"),
    ("export { default } from './stars';", "stars.ts: does not export 'default'"),
    ("import { nope } from './a'; export { nope };", "a.ts: does not export 'nope'"),
    ("export { nope };", "index.ts: exports 'nope', which the file does not declare"),
    ("export default nope;", "index.ts: exports 'nope'"),
    ("export * from './gone';", "index.ts: './gone' does not exist in the contract"),
    ("import { X } from './gone'; export type Y = X;", "index.ts: './gone' does not exist"),
    ("export { a } from '@c/gone';", "index.ts: '@c/gone' does not exist"),
    ("export { a } from './old';", "'./old' means old.js, which is not TypeScript"),
    ("export { default } from './data.json';", "data.json, which is not TypeScript"),
])
def test_a11_3_a_name_that_leads_nowhere_fails(surface, source, message):
    files = {
        "a.ts": "export const a: 1 = 1;", "star.ts": "export * from './a'; export * from 'zod';",
        "d.ts": "export default class {}", "stars.ts": "export * from './d';", "old.js": "", "data.json": "{}",
        "tsconfig.json": '{"compilerOptions": {"paths": {"@c/*": ["./*"]}}}',
    }
    with pytest.raises(ValueError, match=message.replace(".", r"\.")):
        surface(source, files)


def test_a11_3_names_outside_the_contract_keep_their_text(surface):
    assert surface("export { A } from '../other/types'; import { B } from '..'; export { B };") == [
        'index.ts::export A = A from "../other/types"', 'index.ts::export B = B from ".."',
    ]


def test_a11_3_an_alias_inside_the_contract_is_followed(surface):
    files = {"a.ts": "export const a: 1 = 1;", "a.js": "", "tsconfig.json": '{"compilerOptions": {"paths": {"@c/*": ["./*"]}}}'}
    assert "index.ts::export a = const a : 1" in surface("export { a } from '@c/a.js';", files)
    with pytest.raises(ValueError, match=r"cannot read tsconfig\.json"):
        surface("export { a } from '@c/a';", {**files, "tsconfig.json": "{"})


def test_a11_3_unused_broken_imports_are_not_the_surface(surface):
    assert surface("import { x } from './gone'; import './side.css'; export const a: 1 = x;") == ["index.ts::export a = const a : 1"]


def test_a11_3_declaration_files_export_without_the_word(surface):
    index = "export const x: 1 = 1;"
    files = {
        "open.d.ts": "export interface A { b: B } interface B { c: 1 } declare const d: string;",
        "closed.d.ts": "interface A { b: B } interface B { c: 1 } declare const d: string; interface Unused {} export { A };",
        "default.d.ts": "declare const a: 1; declare const hidden: 2; export default a;",
        "script.d.ts": "interface G { a: 1 } declare function g(): void;",
        "script.ts": "type H = 1",
    }
    assert surface(index, files) == [
        "closed.d.ts::export A = interface A { b : B ; }", "closed.d.ts::local B = interface B { c : 1 ; }",
        "default.d.ts::export default = const a : 1", "index.ts::export x = const x : 1",
        "open.d.ts::export A = interface A { b : B ; }", "open.d.ts::export B = interface B { c : 1 ; }",
        "open.d.ts::export d = const d : string",
        "script.d.ts::global G = interface G { a : 1 ; }", "script.d.ts::global g = function g ( ) : void",
        "script.ts::global H = type H = 1",
    ]


def test_a11_3_every_suffix_is_read_and_packages_are_not(surface):
    files = {
        "a.mts": "export const a: 1 = 1", "b.cts": "export const b: 1 = 1", "c.tsx": "export const C = (p: P): E => <p.x a={1} />;",
        "D.TS": "export const d: 1 = 1", "node_modules/p/index.ts": "export const broken = ;",
    }
    items = surface("export {}", files)
    assert [item.split("::")[0] for item in items] == ["D.TS", "a.mts", "b.cts", "c.tsx"]


def test_a11_3_a_folder_without_a_surface_fails(surface, tmp_path):
    with pytest.raises(ValueError, match="exports nothing"):
        surface("// nothing yet\n")
    (tmp_path / "py").mkdir()
    (tmp_path / "py" / "a.py").write_text("def f(): ...\n", encoding="utf-8")
    with pytest.raises(ValueError, match="holds no TypeScript"):
        ts_surface.surface_items(tmp_path / "py")
    with pytest.raises(ValueError, match="holds no TypeScript"):
        ts_surface.surface_items(tmp_path / "gone")
    for other in ("main.ts", "sub/index.ts", "index.tsx", "index.d.ts"):
        folder = tmp_path / other.replace("/", "_")
        (folder / other).parent.mkdir(parents=True)
        (folder / other).write_text("export const a: 1 = 1", encoding="utf-8")
        with pytest.raises(ValueError, match="no index.ts at its top"):
            ts_surface.surface_items(folder)


# --- the text --------------------------------------------------------------


@pytest.mark.parametrize(("one", "two"), [
    ("export function f(a:string,b:number):void{}", "export function f(\n  a: string, // first\n  b: number,\n): void { return }"),
    ("export type T = 'a' | \"b\"", "export type T =\n  | \"a\" /* x */\n  | 'b';"),
    ("export type T = A & B", "export type T =\n  & A\n  & B"),
    ("export interface I { a: string, b: { c: 1, d: 2 } }", "export interface I {\n  a: string;\n  b: { c: 1; d: 2; };\n}\n"),
    ("export const f = <T,>(a: [T, T]): X<T> => a", "export const f = <T>(a: [T, T,]): X<T,> => { return a }"),
    ("export type T = `a\n${B}`", "export type T = `a\r\n${B}`"),
    ("export function f(): Promise<void> { throw 1 }", "export async function f(): Promise<void> { await x }"),
    ("export function f(c: () => number = () => { return 1 }): void {}", "export function f(c: () => number = () => { return 2 }): void {}"),
    ("export const a: unique  symbol = 1", "\ufeffexport const a: unique symbol = 2"),
    ("#!/usr/bin/env node\nexport const a: 1 = 1", "export const a: 1 = 1"),
])
def test_a11_3_layout_and_bodies_do_not_count(surface, one, two):
    assert surface(one) == surface(two)


@pytest.mark.parametrize(("one", "two"), [
    ("export type T = 'a b'", "export type T = 'a  b'"),
    ("export type T = `a b`", "export type T = `a  b`"),
    ("export type T = '\" | \"'", "export type T = \"\" | \"\""),
    ("export function f(a: string): void {}", "export function f(a?: string): void {}"),
    ("export function f(a: 1 = 1): void {}", "export function f(a: 1): void {}"),
    ("export const enum E { A = 1 }", "export const enum E { A = 2 }"),
    ("export const a: 1 = 1", "export let a: 1 = 1"),
    ("class A {} export { A }", "class A {} export type { A }"),
    ("export type T = [a?: 1]", "export type T = [a: 1]"),
    ("export class C { protected a: 1 }", "export class C { a: 1 }"),
    ("export class C { get a(): 1 {} }", "export class C { get a(): 1 {} set a(v: 1) {} }"),
    ("export { a } from 'p'", "export { a } from 'q'"),
])
def test_a11_3_a_difference_in_types_counts(surface, one, two):
    assert surface(one) != surface(two)


def test_a11_3_a_very_long_union_is_no_problem(surface):
    names = " | ".join(f'"n{number}"' for number in range(5000))
    [item] = surface(f"export type Icon = {names};")
    assert item.endswith('"n4999"')


# --- the sample contracts --------------------------------------------------


def test_a11_3_filling_the_sample_contract_keeps_its_surface():
    stub = ts_surface.surface_items(SAMPLES / "stub")
    assert stub == ts_surface.surface_items(SAMPLES / "filled")
    assert "index.ts::local Options = interface Options { mode : \"fast\" | \"safe\" ; retries ? : number ; }" in stub


# --- test-file names -------------------------------------------------------


@pytest.mark.parametrize("rel", [
    "a.test.ts", "src/a.test.tsx", "a.spec.mts", "a.spec.cts", "web/src/__tests__/a.ts", "__tests__/deep/a.tsx", "a.test.js",
    "a.b.spec.jsx", "__tests__/a.mjs", "src\\__tests__\\a.ts", "test_a.py", "src/a_test.py", "tests/a.py", "tools/tests/deep/conftest.py",
])
def test_a11_4_each_test_file_name_is_found(rel):
    assert ts_surface.is_test_file(rel)


@pytest.mark.parametrize("rel", [
    "a.ts", "test.ts", "tests/a.ts", "test_a.ts", "a.tests.ts", "latest.ts", "__tests__.ts", "a.py", "testing_a.py", "tests.py",
    "__tests__/a.py", "a.test.py", "__tests__/__snapshots__/a.test.ts.snap", "__tests__/data.json", "a.test.md", "tests/data.json", "",
])
def test_a11_4_other_files_are_not_tests(rel):
    assert not ts_surface.is_test_file(rel)

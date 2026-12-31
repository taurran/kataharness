"""What an approved install may fetch, decided from text (codex-host-parity DESIGN L28, L29; plan task T4, step 6)."""
from __future__ import annotations

import json

import pytest

import lockfiles
from lockfiles import LockError, check_lock, check_npmrc, check_package, check_requirements, manager_of

NPM = lockfiles.NPM_REGISTRY
OTHER = "https://npm.acme.example/registry/"
WORKSPACE = {"packages/core", "packages/web"}
HASH = "sha512-" + "A" * 86 + "=="


def archive(name: str, version: str = "1.0.0", base: str = NPM, /, **fields) -> dict:
    file = name.rpartition("/")[2]
    return {"version": version, "resolved": f"{base}{name}/-/{file}-{version}.tgz", "integrity": HASH, **fields}


#: Everything that is allowed: archives, a scoped one, an alias, a nested one, own packages, a bundled package.
CLEAN = {
    "": {"name": "sample", "workspaces": ["packages/*", "!packages/old"], "dependencies": {"core": "file:packages/core", "left": "^1.0.0"},
         "devDependencies": {"right": "npm:@acme/right@1 || 2", "tagged": "latest", "any": ""}},
    "node_modules/left": archive("left", dependencies={"deep": "~1.2.0 - 2", "ranged": ">=1 <3"}, peerDependencies={"any": "*"}),
    "node_modules/left/node_modules/deep": archive("deep"),
    "node_modules/@acme/tool": archive("@acme/tool", "1.0.0", OTHER),
    "node_modules/right": archive("@acme/right", name="@acme/right"),
    "node_modules/bundler": archive("bundler"),
    "node_modules/bundler/node_modules/inner": {"version": "1.0.0", "inBundle": True},
    "node_modules/bundler/node_modules/inner/node_modules/core": {"version": "1.0.0", "inBundle": True},
    "node_modules/core": {"resolved": "packages/core", "link": True},
    "packages/core": {"version": "1.0.0", "dependencies": {"web": "file:../web"}},
    "packages/web": {"version": "1.0.0"},
    "packages/web/node_modules/left": archive("left", "2.0.0"),
}


def lock(entries: dict | None = None, version: object = 3) -> str:
    return json.dumps({"name": "sample", "lockfileVersion": version, "requires": True, "packages": CLEAN | (entries or {})})


def refused(entries: dict, registries=(NPM, OTHER)) -> list[str]:
    return check_lock("package-lock.json", lock(entries), WORKSPACE, registries)


# --------------------------------------------------------------------------- #
# npm's lockfiles
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("name", ["package-lock.json", "npm-shrinkwrap.json", "web/package-lock.json"])
@pytest.mark.parametrize("version", [2, 3])
def test_l28_a_clean_npm_lockfile_passes(name, version):
    assert check_lock(name, lock(version=version), WORKSPACE, [NPM, OTHER]) == []
    assert check_lock(name, lock(version=version), WORKSPACE, [NPM.rstrip("/"), OTHER.rstrip("/")]) == []
    assert lockfiles.hosts(name, lock(version=version)) == ["npm.acme.example", "registry.npmjs.org"]


@pytest.mark.parametrize(("entry", "why"), [
    ({"resolved": "git+ssh://git@github.com/a/bad.git#0123", "integrity": HASH}, "not a package archive"),
    ({"resolved": "git+https://github.com/a/bad.git#0123"}, "not a package archive"),
    ({"resolved": "file:../bad", "integrity": HASH}, "not a package archive"),
    ({"resolved": "file:bad-1.0.0.tgz", "integrity": HASH}, "not a package archive"),
    ({"resolved": "../bad", "link": True}, "is a link to ../bad"),
    ({"resolved": "packages/other", "link": True}, "is a link to packages/other"),
    ({"link": True}, "is a link to None"),
    ({"resolved": ["packages/core"], "link": True}, "is a link to"),
    ({"version": "1.0.0"}, "names no archive"),
    ({"resolved": f"{NPM}bad/-/bad-1.0.0.tgz"}, "no integrity value"),
    ({"resolved": f"{NPM}bad/-/bad-1.0.0.tgz", "integrity": ""}, "no integrity value"),
    ({"resolved": f"{NPM}bad/-/bad-1.0.0.tgz", "integrity": "md5-AAAA"}, "no integrity value"),
    ({"resolved": f"{NPM}worse/-/worse-1.0.0.tgz", "integrity": HASH}, "not an archive of bad"),
    ({"resolved": f"{NPM}bad/-/bad-1.0.0.tgz", "integrity": HASH, "name": "../x"}, "not a package archive"),
    ({"resolved": f"{NPM}bad/bad-1.0.0.tgz", "integrity": HASH}, "not a package archive"),
    ({"resolved": f"{NPM}bad/-/bad-1.0.0.zip", "integrity": HASH}, "not a package archive"),
    ({"resolved": f"{NPM}bad/-/bad-1.0.0.tgz?x=1", "integrity": HASH}, "not a package archive"),
    ({"resolved": f"{NPM}../x/bad/-/bad-1.0.0.tgz", "integrity": HASH}, "not a package archive"),
    ({"resolved": "http://registry.npmjs.org/bad/-/bad-1.0.0.tgz", "integrity": HASH}, "not a package archive"),
    ({"resolved": "https://me:secret@registry.npmjs.org/bad/-/bad-1.0.0.tgz", "integrity": HASH}, "not a package archive"),
    ({"resolved": "https://elsewhere.example/bad/-/bad-1.0.0.tgz", "integrity": HASH}, "not below a registry in use"),
    ({"resolved": f"{NPM}more/bad/-/bad-1.0.0.tgz", "integrity": HASH}, "not below a registry in use"),
    ({"version": "1.0.0", "inBundle": True}, "is in no archive"),
    ({"inBundle": True, "resolved": "git+https://github.com/a/bad.git"}, "not a package archive"),
])
def test_l28_an_entry_that_is_no_checked_archive_is_refused_by_name(entry, why):
    [line] = refused({"node_modules/bad": entry})
    assert line.startswith("node_modules/bad: ") and why in line
    assert "secret" not in line


@pytest.mark.parametrize(("address", "first_look"), [
    ("https://github.com/a/b.tgz", False), ("https://gitlab.com/a/b.tgz", False), ("https://bitbucket.org/a/b.tgz", False),
    ("https://github.com/b/-/b.tgz", True), ("https://gitlab.com/b/-/b.tgz", True), ("https://bitbucket.org/b/-/b.tgz", True),
])
def test_r_b2_an_address_that_npm_reads_as_git_is_refused_with_an_integrity_value(address, first_look):
    entry = {"node_modules/b": {"version": "1.0.0", "resolved": address, "integrity": HASH}}
    assert [line.startswith(f"node_modules/b: {address}") for line in refused(entry)] == [True]
    assert (refused(entry, None) == []) is first_look  # without registries only the form can be judged


def test_l28_an_archive_counts_below_the_registry_that_is_in_use():
    gitlab = "https://gitlab.com/api/v4/packages/npm/"
    entry = {"node_modules/@acme/b": archive("@acme/b", "1.0.0", gitlab)}
    assert refused(entry, [NPM, OTHER, gitlab]) == []
    assert len(refused(entry)) == 1
    encoded = {"node_modules/@acme/b": {**archive("@acme/b"), "resolved": f"{NPM}@acme%2fb/-/b-1.0.0.tgz"}}
    assert refused(encoded) == []


@pytest.mark.parametrize("place", [
    "../outside", "/outside", "packages/../../outside", "packages/other", "C:/outside", "packages\\core", "./packages/core",
    "../node_modules/x", "/node_modules/x", "packages/other/node_modules/x", "node_modules/../x", "node_modules/a/../../../x",
    "node_modules/", "node_modules/.bin", "node_modules/left/./node_modules/x",
])
def test_l28_a_package_path_that_is_not_the_projects_is_refused(place):
    [line] = refused({place: archive("x")})
    assert line.startswith(f"{place}: ")


@pytest.mark.parametrize("pattern", ["../*", "packages/../../x", "/abs/*", "~/x", "C:/x", "a\\b", "!../x"])
def test_l28_a_workspace_pattern_that_leaves_the_folder_is_refused(pattern):
    package = {"name": "sample", "workspaces": ["packages/*", pattern]}
    assert refused({"": package}) == [f"the project: workspace {pattern}"]
    assert check_package(json.dumps(package)) == [f"workspace {pattern}"]
    assert check_package(json.dumps({"workspaces": {"packages": [pattern]}})) == [f"workspace {pattern}"]
    assert check_package(json.dumps({"workspaces": pattern})) == [f"workspace {pattern}"]


def test_l28_what_an_archive_depends_on_must_come_from_a_registry_too():
    for spec in ("git+https://github.com/a/b.git", "https://elsewhere.example/b.tgz", "file:packages/core", "a/b"):
        assert refused({"node_modules/x": archive("x", dependencies={"b": spec})}) == [f"node_modules/x: dependencies b: {spec}"]
    assert refused({"packages/web": {"devDependencies": {"b": "a/b"}}}) == ["packages/web: devDependencies b: a/b"]


@pytest.mark.parametrize("text", [
    lock(version=1), lock(version=4), lock(version="3"), lock(version=True), lock(version=None), "{", "[]", "", "\ufeff{}",
    json.dumps({"lockfileVersion": 1, "dependencies": {}}), json.dumps({"lockfileVersion": 3}),
    json.dumps({"lockfileVersion": 3, "packages": []}), lock({"node_modules/x": "1.0.0"}),
])
def test_l28_an_unknown_version_or_form_is_refused(text):
    assert len(check_lock("package-lock.json", text, WORKSPACE, [NPM, OTHER])) == 1
    with pytest.raises(LockError):
        lockfiles.hosts("package-lock.json", text)


@pytest.mark.parametrize("name", ["yarn.lock", "pnpm-lock.yaml", "bun.lock", "package.json"])
def test_am_52_a_lockfile_of_another_manager_is_not_judged(name):
    assert check_lock(name, lock(), WORKSPACE, [NPM, OTHER]) == [f"{name} is not a lockfile that Kata can check"]


# --------------------------------------------------------------------------- #
# package.json
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("spec", [
    "git+ssh://git@github.com/a/b.git", "git://github.com/a/b", "github:a/b", "a/b", "a/b#main", "https://elsewhere.example/b.tgz",
    "http://elsewhere.example/b", "file:../b", "file:/b", "file:~/b", "file:packages/other", "link:packages/core", "./b", "../b",
    "~/b", "/b", "b.tgz", "b.TAR.GZ", "b.tar", "workspace:*", "npm:b@a/b", "npm:../b", ".", 1, None, {"x": "1"},
])
@pytest.mark.parametrize("kind", ["dependencies", "devDependencies", "optionalDependencies", "peerDependencies"])
def test_l28_a_dependency_from_elsewhere_is_refused_by_name(kind, spec):
    [line] = check_package(json.dumps({kind: {"good": "^1.0.0", "b": spec}}), ".", WORKSPACE)
    assert line.startswith(f"{kind} b: ")


def test_l28_versions_ranges_tags_and_own_packages_are_allowed():
    package = dict(CLEAN[""], dependencies={"a": "1.2.3", "b": "~1.2 || >=2 <3", "c": "*", "d": "next", "e": "npm:@x/y@^1.0.0", "f": "npm:y"},
                   overrides={"a": "1.0.0", "b": {".": "$c", "c": "npm:d@1"}})
    assert check_package(json.dumps(package), ".", WORKSPACE) == []
    assert check_package('{"dependencies": {"web": "file:../web/"}}', "packages/core", WORKSPACE) == []
    assert check_package("{}") == []


def test_l28_an_override_from_elsewhere_is_refused():
    text = json.dumps({"overrides": {"a": {"b": {".": "https://me:secret@elsewhere.example/b.tgz"}}}})
    assert check_package(text) == ["overrides: https://elsewhere.example/b.tgz"]


@pytest.mark.parametrize("text", ["{", "[]", '{"dependencies": ["a"]}', '{"dependencies": {"../a": "1"}}'])
def test_l28_a_package_file_that_cannot_be_read_is_refused(text):
    assert len(check_package(text)) == 1


@pytest.mark.parametrize(("package", "files", "manager"), [
    ({}, [], "npm"), ({}, ["package-lock.json"], "npm"), ({"packageManager": "npm@11.2.0"}, ["npm-shrinkwrap.json"], "npm"),
    ({"packageManager": "pnpm@9.1.0+sha512.ab"}, [], "pnpm"), ({"packageManager": "yarn@4.1.0"}, ["package-lock.json"], "yarn"),
    ({"packageManager": "bun@1.2"}, ["package-lock.json"], "bun"), ({"packageManager": "other@1"}, [], "other"),
    ({"devEngines": {"packageManager": {"name": "pnpm", "onFail": "error"}}}, ["package-lock.json"], "pnpm"),
    ({"devEngines": {"packageManager": [{"name": "npm"}, {"name": "yarn"}]}}, [], "yarn"),
    ({"devEngines": {"packageManager": {"name": "npm"}}}, [], "npm"), ({"devEngines": {"runtime": {"name": "node"}}}, [], "npm"),
    ({}, ["pnpm-lock.yaml"], "pnpm"), ({}, ["package-lock.json", "yarn.lock"], "yarn"),
    ({}, ["bun.lock"], "bun"), ({}, ["bun.lockb", "package-lock.json"], "bun"),
    ({"packageManager": "npm@11"}, ["pnpm-lock.yaml", "package-lock.json"], "pnpm"),
])
def test_am_52_the_manager_of_a_project(package, files, manager):
    assert manager_of(json.dumps(package), files) == manager


def test_am_52_a_package_file_without_json_names_no_manager():
    with pytest.raises(LockError):
        manager_of("{", [])


# --------------------------------------------------------------------------- #
# .npmrc
# --------------------------------------------------------------------------- #


def test_l28_the_allowed_npmrc_keys():
    text = (f"; a comment\n# another with ${{HOME}}\n\nregistry={NPM}\r\n@acme:registry = {OTHER}\nsave-exact=true\nsave-prefix=~\nengine-strict\n"
            "legacy-peer-deps=false\nstrict-peer-dependencies=false\nauto-install-peers=true\nfund=false\naudit=false\n")
    assert check_npmrc(text) == [] and check_npmrc("") == []
    assert lockfiles.npmrc_registries(text) == [NPM, OTHER]


@pytest.mark.parametrize("key", [
    "git", "script-shell", "node-options", "ignore-scripts", "allow-git", "cafile", "prefix", "globalconfig", "userconfig", "proxy", "https-proxy",
    "cache", "node-gyp", "//registry.npmjs.org/:_authToken", "_auth", "registry[]", '"registry"', "Registry", "@acme:registry:x", "[section]",
    "onload-script", "replace-registry-host", "\ufeffregistry", "@:registry",
])
def test_l28_any_other_npmrc_key_is_refused_without_its_value(key):
    [line] = check_npmrc(f"fund=false\n{key}=https://secret.example/\n")
    assert key in line and "secret" not in line


@pytest.mark.parametrize("value", [
    "http://registry.example/", "registry.example", "", "//registry.example/", "https://me:secret@registry.example/", "file:///x",
    "https://registry.example/?token=secret", '"https://registry.example/"', "https://registry.example/../x", "https://registry.example ; x",
])
@pytest.mark.parametrize("key", ["registry", "@acme:registry"])
def test_l28_a_registry_that_is_no_plain_https_address_is_refused(key, value):
    assert check_npmrc(f"{key}={value}") == [f"{key} is not a plain https address"]


@pytest.mark.parametrize("line", ["registry=https://${HOST}/", "save-prefix=${TOKEN}", "@acme:registry=${X}"])
def test_l28_a_value_from_the_environment_is_refused(line):
    [refusal] = check_npmrc(line)
    assert refusal == f"{line.partition('=')[0]} takes its value from the environment"


def test_l28_lines_end_where_npm_ends_them():
    assert len(check_npmrc("fund=false\rgit=./x")) == 1
    assert check_npmrc("save-prefix=\u2028git=./x") == []  # one line for npm, so git is not set


# --------------------------------------------------------------------------- #
# uv
# --------------------------------------------------------------------------- #

UV = '''version = 1
revision = 3

[[package]]
name = "sample"
source = { virtual = "." }

[[package]]
name = "a"
version = "1.0"
source = { registry = "https://pypi.org/simple" }
sdist = { url = "https://files.pythonhosted.org/a.tar.gz", hash = "sha256:00" }
wheels = [{ url = "https://wheels.example:8443/a.whl", hash = "sha256:00" }]

[[package]]
name = "b"
version = "1.0"
source = { registry = "https://index.example/simple" }

[[package]]
name = "c"
version = "1.0"
source = { registry = "https://pypi.org/simple" }
'''


def test_l29_the_indexes_and_hosts_of_uv_lock():
    assert lockfiles.uv_indexes(UV) == ["https://pypi.org/simple", "https://index.example/simple"]
    assert lockfiles.hosts("tools/uv.lock", UV) == ["files.pythonhosted.org", "index.example", "pypi.org", "wheels.example:8443"]
    assert lockfiles.uv_indexes("version = 1\n") == [] and lockfiles.hosts("uv.lock", "version = 1\n") == []


@pytest.mark.parametrize("index", ["http://index.example/simple", "../mirror", "file:///mirror", "https://me:secret@index.example/simple"])
def test_l29_an_index_that_is_not_https_is_refused_by_name(index):
    with pytest.raises(LockError) as caught:
        lockfiles.uv_indexes(UV.replace("https://index.example/simple", index))
    [name] = caught.value.items
    assert name == index.replace("me:secret@", "") and name in str(caught.value)


@pytest.mark.parametrize("text", ["version = 2\n", "", "version = [", "version = 1\npackage = 3\n"])
def test_l29_an_unknown_uv_lock_is_refused(text):
    with pytest.raises(LockError):
        lockfiles.uv_indexes(text)


SHA = "--hash=sha256:" + "0" * 64


def test_l29_exported_requirements_pass():
    text = (f"# made by uv\na==1.0 ; sys_platform == 'win32' \\\n    {SHA} \\\n    {SHA}\n    # via b\nb[x,y]==2!1.0+cpu \\\r\n    {SHA}\n"
            f"C.d_e-f==1.0.post1 {SHA}\n")
    assert check_requirements(text) == [] and check_requirements("") == []


@pytest.mark.parametrize("line", [
    "-e ./x", "../x", "./x", "x @ https://elsewhere.example/x.whl", "git+https://github.com/a/x.git", "https://elsewhere.example/x.whl",
    "--index-url https://elsewhere.example/simple", "-r other.txt", "x", "x>=1", "x==1 ; '1' == '1' --config-settings=a=b",
    "x @ file:///x", "/x", "x==1 ; extra @ 'y'",
])
def test_l29_an_exported_line_from_elsewhere_is_refused_by_name(line):
    refusals = check_requirements(f"a==1.0 {SHA}\n{line} {SHA}\n")
    assert len(refusals) == 1 and refusals[0].startswith(line)


@pytest.mark.parametrize("line", ["x==1", "x==1 --hash=md5:0", f"x==1 {SHA} --hash=sha256:zz"])
def test_l29_a_line_without_a_good_hash_is_refused(line):
    assert check_requirements(line) == ["x==1 has no hash"]

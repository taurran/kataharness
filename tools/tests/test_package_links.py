"""Tests for tools/package_links.py: a node_modules folder of links (DESIGN L28).

Every tree is built in ``tmp_path``, because this repository ignores the name ``node_modules``.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

import package_links
from package_links import LinkError, link_tree, unlink_tree

needs_links = pytest.mark.skipif(os.name == "nt", reason="Windows unverified")


def _write(path: Path, text: str = "x\n") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _package(folder: Path, **fields) -> Path:
    _write(folder / "package.json", json.dumps({"name": folder.name, **fields}))
    return folder


def _link(path: Path, target: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.symlink_to(target)


def _snapshot(root: Path) -> dict[str, str]:
    """Every entry below *root* with its kind and content; links are read, never followed."""
    found: dict[str, str] = {}
    for folder, dirs, files in os.walk(root):
        for name in dirs + files:
            path = Path(folder, name)
            rel = path.relative_to(root).as_posix()
            if path.is_symlink():
                found[rel] = "link " + os.readlink(path)
            elif path.is_dir():
                found[rel] = "folder"
            else:
                found[rel] = "file " + hashlib.sha256(path.read_bytes()).hexdigest()
    return found


@pytest.fixture
def trees(tmp_path: Path) -> tuple[Path, Path]:
    """``main`` with an npm workspace install, and a worktree ``wt`` that holds only tracked files."""
    main, wt = tmp_path / "main", tmp_path / "wt"
    for root in (main, wt):
        _package(root, workspaces=["packages/*"], devDependencies={"vitest": "1"})
        _write(root / "package-lock.json", "{}")
        _write(root / "packages/core/src/index.js", f"module.exports = {root.name!r}\n")
        _package(root / "packages/core", bin={"core": "cli.js"})
        _write(root / "packages/core/cli.js", "#!/usr/bin/env node\n")
        _package(root / "packages/web", dependencies={"left": "2"})
    modules = main / "node_modules"
    _package(_write(modules / "vitest/vitest.mjs").parent)
    _package(_write(modules / "@types/node/index.d.ts").parent)
    _package(modules / "left", version="1.0.0")
    _package(main / "packages/web/node_modules/left", version="2.0.0")
    _write(modules / ".package-lock.json", "{}")
    _write(modules / ".vite/results.json", "{}")
    if os.name != "nt":
        _link(modules / "@app/core", "../../packages/core")
        _link(modules / ".bin/vitest", "../vitest/vitest.mjs")
        _link(modules / ".bin/core", "../../packages/core/cli.js")
        _link(modules / ".bin/built", "../../packages/core/dist/built.js")
    return main, wt


# --- link_tree ----------------------------------------------------------------------------------


@needs_links
def test_a11_6_workspace_scoped_and_bin_entries_resolve_as_designed(trees):
    main, wt = trees
    links = link_tree(main, wt)

    real_main, real_wt = str(main.resolve()), str(wt.resolve())
    assert links == {
        "node_modules/.bin/built": f"{real_wt}/packages/core/dist/built.js",
        "node_modules/.bin/core": f"{real_wt}/packages/core/cli.js",
        "node_modules/.bin/vitest": f"{real_main}/node_modules/vitest/vitest.mjs",
        "node_modules/@app/core": f"{real_wt}/packages/core",
        "node_modules/@types/node": f"{real_main}/node_modules/@types/node",
        "node_modules/left": f"{real_main}/node_modules/left",
        "node_modules/vitest": f"{real_main}/node_modules/vitest",
        "packages/web/node_modules/left": f"{real_main}/packages/web/node_modules/left",
    }
    assert list(links) == sorted(links)
    for rel, target in links.items():
        assert (wt / rel).is_symlink() and os.readlink(wt / rel) == target
    for folder in ("node_modules", "node_modules/@app", "node_modules/@types", "node_modules/.bin"):
        assert (wt / folder).is_dir() and not (wt / folder).is_symlink(), folder
    assert "wt" in (wt / "node_modules/@app/core/src/index.js").read_text(encoding="utf-8")


@needs_links
def test_a11_6_a_second_call_gives_the_same_map_and_changes_nothing(trees):
    main, wt = trees
    first = link_tree(main, wt)
    before = _snapshot(wt)
    assert link_tree(main, wt) == first
    assert _snapshot(wt) == before


@needs_links
def test_a11_6_linking_changes_nothing_in_the_source(trees):
    main, wt = trees
    before = _snapshot(main)
    link_tree(main, wt)
    assert _snapshot(main) == before


@needs_links
def test_a11_6_the_managers_own_files_and_caches_are_not_linked(trees):
    """A linked ``.vite`` cache would let a test in the worktree write into the main checkout."""
    main, wt = trees
    link_tree(main, wt)
    assert sorted(p.name for p in (wt / "node_modules").iterdir()) == [
        ".bin", "@app", "@types", "left", "vitest",
    ]


@needs_links
def test_a11_6_pnpm_layout_links_to_the_store(tmp_path):
    main, wt = tmp_path / "main", tmp_path / "wt"
    for root in (main, wt):
        _package(root / "packages/a")
        _package(root / "packages/b")
    store = _package(main / "node_modules/.pnpm/zod@3.0.0/node_modules/zod")
    _write(main / "packages/a/node_modules/.bin/zod", "#!/bin/sh\n")
    _link(main / "packages/a/node_modules/zod", "../../../node_modules/.pnpm/zod@3.0.0/node_modules/zod")
    _link(main / "packages/a/node_modules/b", "../../b")
    assert link_tree(main, wt) == {
        "packages/a/node_modules/.bin/zod": str((main / "packages/a/node_modules/.bin/zod").resolve()),
        "packages/a/node_modules/b": str((wt / "packages/b").resolve()),
        "packages/a/node_modules/zod": str(store.resolve()),
    }


@needs_links
def test_a11_6_a_package_that_the_worktree_does_not_have_never_links_to_main(trees):
    main, wt = trees
    shutil.rmtree(wt / "packages/core")
    links = link_tree(main, wt)
    assert "node_modules/@app/core" not in links and "node_modules/.bin/core" not in links
    assert not any("packages/core" in target for target in links.values())


@needs_links
def test_a11_6_only_package_folders_of_the_worktree_get_links(trees):
    """The worktree holds the tracked files, so an untracked package folder of main is left out."""
    main, wt = trees
    _package(main / "scratch")
    _package(main / "scratch/node_modules/left")
    _package(wt / "packages/new")
    links = link_tree(main, wt)
    assert not any(rel.startswith(("scratch", "packages/new")) for rel in links)
    assert not (wt / "scratch").exists()


@needs_links
def test_a11_6_packages_inside_other_folders_are_not_package_folders(trees):
    """A package.json below node_modules, .git, .kata or a linked folder is not one of the project."""
    main, wt = trees
    for hidden in ("node_modules/.vite", ".kata/worktrees/T1", ".git/x"):
        _package(wt / hidden)
        _package(main / hidden / "node_modules/deep")
    (wt / "docs").mkdir()
    _package(main / "docs/node_modules/deep")
    _package(main / "alias/node_modules/deep")
    (wt / "alias").symlink_to(wt / "packages/core", target_is_directory=True)
    links = link_tree(main, wt)
    assert not any("deep" in rel for rel in links)
    assert not (wt / "packages/core/node_modules").exists()


@needs_links
def test_a11_6_an_entry_from_outside_the_project_leads_to_its_resolved_target(trees, tmp_path):
    main, wt = trees
    outside = _package(tmp_path / "elsewhere/tool")
    _link(main / "node_modules/hop", str(outside))
    _link(main / "node_modules/tool", "hop")
    links = link_tree(main, wt)
    assert links["node_modules/tool"] == links["node_modules/hop"] == str(outside.resolve())


@needs_links
@pytest.mark.parametrize("skip", ["node_modules/@types/node", "node_modules/@types", "node_modules/@types/"])
def test_a11_6_skip_leaves_out_one_entry_or_folder(trees, skip):
    main, wt = trees
    everything = link_tree(main, wt)
    unlink_tree(wt, everything)
    links = link_tree(main, wt, skip=(skip,))
    assert set(everything) - set(links) == {"node_modules/@types/node"}
    assert not (wt / "node_modules/@types").exists()


@needs_links
def test_a11_6_skip_compares_whole_names(trees):
    main, wt = trees
    _package(main / "node_modules/left-pad")
    links = link_tree(main, wt, skip=("node_modules/left",))
    assert "node_modules/left-pad" in links and "node_modules/left" not in links


def test_a11_6_a_project_without_packages_gives_an_empty_map(tmp_path):
    (tmp_path / "main").mkdir()
    _write(tmp_path / "wt/pyproject.toml")
    before = _snapshot(tmp_path)
    assert link_tree(tmp_path / "main", tmp_path / "wt") == {}
    assert _snapshot(tmp_path) == before


@needs_links
@pytest.mark.skipif(shutil.which("node") is None, reason="node not found")
def test_a11_6_node_loads_the_worktrees_own_package(trees):
    main, wt = trees
    for root in (main, wt):
        _package(root / "packages/core", main="src/index.js")
    link_tree(main, wt)
    done = subprocess.run(
        ["node", "-e", "console.log(require('@app/core'), require('left/package.json').version)"],
        cwd=wt / "packages/web", capture_output=True, text=True, timeout=60, check=True,
    )
    assert done.stdout.split() == ["wt", "2.0.0"]


# --- refusals -----------------------------------------------------------------------------------


@pytest.mark.parametrize("name", [".pnp.cjs", ".pnp.js"])
def test_a11_6_plug_and_play_is_refused_by_name(trees, name):
    main, wt = trees
    _write(main / name)
    with pytest.raises(LinkError, match="Plug'n'Play") as caught:
        link_tree(main, wt)
    assert caught.value.items == (name,)
    assert not (wt / "node_modules").exists()


@pytest.mark.parametrize("fields", [{"dependencies": {"a": "1"}}, {"devDependencies": {"a": "1"}},
                                    {"workspaces": ["packages/*"]}])
def test_a11_6_nothing_installed_is_refused_and_named(tmp_path, fields):
    main, wt = tmp_path / "main", tmp_path / "wt"
    for root in (main, wt):
        _package(root / "web", **fields)
        _write(root / "web/pnpm-lock.yaml")
    _write(main / "web/node_modules/.cache/x")
    with pytest.raises(LinkError, match="installed") as caught:
        link_tree(main, wt)
    assert caught.value.items == ("web",)


@pytest.mark.parametrize("text", ["{", "[]"])
def test_a11_6_an_unreadable_package_file_does_not_hide_a_missing_install(tmp_path, text):
    (tmp_path / "main").mkdir()
    _write(tmp_path / "wt/package.json", text)
    _write(tmp_path / "wt/yarn.lock")
    with pytest.raises(LinkError, match="installed"):
        link_tree(tmp_path / "main", tmp_path / "wt")


def test_a11_6_nothing_installed_is_refused_for_a_pnpm_workspace(tmp_path):
    main, wt = tmp_path / "main", tmp_path / "wt"
    main.mkdir()
    _package(wt)
    _write(wt / "pnpm-lock.yaml")
    assert link_tree(main, wt) == {}
    _write(wt / "pnpm-workspace.yaml")
    with pytest.raises(LinkError, match="installed"):
        link_tree(main, wt)


@needs_links
def test_a11_6_a_package_without_dependencies_or_lockfile_needs_no_install(trees, tmp_path):
    """A sample package.json in a Python project must not stop a run."""
    bare, wt = tmp_path / "bare", tmp_path / "bare-wt"
    bare.mkdir()
    _package(wt / "samples/one", dependencies={"a": "1"})
    _package(wt / "samples/two")
    _write(wt / "samples/two/package-lock.json", "{}")
    assert link_tree(bare, wt) == {}
    # and with something installed, one sample with a lockfile does not stop it either
    main, real_wt = trees
    _package(real_wt / "samples/three", dependencies={"a": "1"})
    _write(real_wt / "samples/three/yarn.lock")
    assert "node_modules/left" in link_tree(main, real_wt)


def test_a11_6_a_node_modules_that_is_a_file_is_refused(tmp_path):
    main, wt = tmp_path / "main", tmp_path / "wt"
    _package(wt)
    _write(main / "node_modules")
    with pytest.raises(LinkError, match="not a folder") as caught:
        link_tree(main, wt)
    assert caught.value.items == ("node_modules",)


def test_a11_6_missing_or_equal_folders_are_refused(tmp_path):
    (tmp_path / "main").mkdir()
    with pytest.raises(LinkError, match="no folder"):
        link_tree(tmp_path / "none", tmp_path / "main")
    with pytest.raises(LinkError, match="no folder"):
        link_tree(tmp_path / "main", tmp_path / "none")
    with pytest.raises(LinkError, match="same folder"):
        link_tree(tmp_path / "main", tmp_path / "main")


@needs_links
@pytest.mark.parametrize("rel", ["node_modules", "node_modules/@types", "node_modules/.bin"])
def test_a11_6_a_linked_folder_in_the_worktree_is_never_written_through(trees, tmp_path, rel):
    main, wt = trees
    elsewhere = _write(tmp_path / "elsewhere/kept.txt").parent
    _link(wt / rel, str(elsewhere))
    before = _snapshot(tmp_path)
    with pytest.raises(LinkError) as caught:
        link_tree(main, wt)
    assert rel in caught.value.items
    assert _snapshot(tmp_path) == before


@needs_links
def test_a11_6_a_file_where_a_folder_must_be_is_refused(trees):
    main, wt = trees
    _write(wt / "node_modules")
    with pytest.raises(LinkError) as caught:
        link_tree(main, wt)
    assert caught.value.items == ("node_modules",)


@needs_links
def test_a11_6_an_existing_entry_is_never_replaced(trees):
    main, wt = trees
    _write(wt / "node_modules/left/mine.txt")
    _link(wt / "node_modules/vitest", "somewhere-else")
    before = _snapshot(wt)
    with pytest.raises(LinkError) as caught:
        link_tree(main, wt)
    assert caught.value.items == ("node_modules/left", "node_modules/vitest")
    assert _snapshot(wt) == before


@needs_links
def test_a11_6_a_failure_halfway_leaves_no_new_link(trees, monkeypatch):
    main, wt = trees
    before = _snapshot(wt)
    real, made = os.symlink, []

    def failing(target, path, **kwargs):
        if len(made) == 3:
            raise OSError("disk full")
        made.append(path)
        real(target, path, **kwargs)

    monkeypatch.setattr(package_links.os, "symlink", failing)
    with pytest.raises(LinkError, match="disk full"):
        link_tree(main, wt)
    assert len(made) == 3 and _snapshot(wt) == before


# --- unlink_tree --------------------------------------------------------------------------------


@needs_links
def test_a12_6_targets_keep_their_content_and_count(trees):
    main, wt = trees
    before_main, before_wt = _snapshot(main), _snapshot(wt)
    links = link_tree(main, wt)
    unlink_tree(wt, links)
    assert _snapshot(main) == before_main
    assert _snapshot(wt) == before_wt, "the worktree is as it was, without node_modules"


@needs_links
def test_a12_6_a_second_or_interrupted_removal_finishes(trees):
    main, wt = trees
    before = _snapshot(wt)
    links = link_tree(main, wt)
    (wt / "node_modules/left").unlink()
    unlink_tree(wt, links)
    unlink_tree(wt, links)
    assert _snapshot(wt) == before


@needs_links
def test_a12_6_other_files_in_the_folder_are_kept(trees):
    main, wt = trees
    links = link_tree(main, wt)
    _write(wt / "node_modules/.vite/results.json", "{}")
    unlink_tree(wt, links)
    assert [p.name for p in (wt / "node_modules").iterdir()] == [".vite"]


@needs_links
def test_a12_6_an_entry_that_is_no_longer_katas_link_is_kept_and_named(trees):
    main, wt = trees
    links = link_tree(main, wt)
    (wt / "node_modules/left").unlink()
    _write(wt / "node_modules/left/mine.txt")
    (wt / "node_modules/vitest").unlink()
    (wt / "node_modules/vitest").symlink_to(wt / "packages")
    before = _snapshot(main)
    with pytest.raises(LinkError) as caught:
        unlink_tree(wt, links)
    assert caught.value.items == ("node_modules/left", "node_modules/vitest")
    assert (wt / "node_modules/left/mine.txt").is_file() and (wt / "node_modules/vitest").is_symlink()
    assert not (wt / "node_modules/@app").exists(), "the others are removed all the same"
    assert _snapshot(main) == before


@needs_links
def test_a12_6_a_folder_swapped_for_a_link_is_not_followed(trees, tmp_path):
    """The other folder holds the very same links and an empty folder: neither may be touched."""
    main, wt = trees
    links = link_tree(main, wt)
    shutil.move(wt / "node_modules", tmp_path / "other")
    (tmp_path / "other/.bin/vitest").unlink()
    for name in ("built", "core"):
        (tmp_path / "other/.bin" / name).unlink()
    (wt / "node_modules").symlink_to(tmp_path / "other")
    before = _snapshot(tmp_path / "other")
    with pytest.raises(LinkError) as caught:
        unlink_tree(wt, links)
    assert "node_modules/left" in caught.value.items
    assert _snapshot(tmp_path / "other") == before


@needs_links
@pytest.mark.parametrize("rel", ["../out/node_modules/x", "/abs/node_modules/x", "src/x", "node_modules", "",
                                 "node_modules/../x"])
def test_a12_6_a_map_that_names_anything_else_is_refused_before_any_removal(trees, tmp_path, rel):
    main, wt = trees
    links = link_tree(main, wt)
    _link(tmp_path / "out/node_modules/x", "t")
    _link(wt / "src/x", "t")
    _link(wt / "x", "t")
    before = _snapshot(tmp_path)
    with pytest.raises(LinkError, match="not a package link"):
        unlink_tree(wt, {**links, rel: "t"})
    assert _snapshot(tmp_path) == before

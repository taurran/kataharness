"""project_copy.py - the copy of a project that mutation proofs change instead of the project (bounded-disk B3, B4).

A copy is made once for each worker and restored between proofs, so a long list of proofs costs one copy, not one for each.
Cargo's ``target`` is not copied from the project. Once a proof has built it, it stays in the copy, so that the next proof only builds what changed.

The process that made a copy keeps a lock on a file in it. A copy whose lock is free belongs to a process that is gone, and
the next start deletes it. No link is ever followed.
"""
from __future__ import annotations

import contextlib
import os
import shutil
import stat
import sys
import tempfile
import threading
import time
from pathlib import Path

import disk_space

try:
    import fcntl
except ImportError:
    import msvcrt

    fcntl = None

#: Folders that are never copied (grill D1 of mutation-sandbox).
EXCLUDES = (".git", ".venv", ".kata", "__pycache__", ".pytest_cache", ".ruff_cache", "node_modules")

PREFIX, _TREE, _LOCK = "kata-mutation-", "tree", "owner.lock"
_TAG, _SIGNATURE = "CACHEDIR.TAG", b"Signature: 8a477f597d28d172789f06886806bc55"
#: A copy without a lock file is from an older Kata. After so many seconds nobody works in it any more.
_ABANDONED = 24 * 3600
#: The free space is looked at again after so many copied bytes.
_LOOK_AGAIN = 64_000_000
#: With this much free space nobody has to measure whether a test had enough.
_PLENTY = 20 * disk_space.GB
_WAITS = (0.1, 0.3, 0.6, 1.0)


def is_tagged_cache(folder: str | os.PathLike[str]) -> bool:
    """True for a folder that a build tool marked as a cache, as https://bford.info/cachedir/ describes.

    An environment is none, although uv marks it: making it again can need a network.
    """
    tag = os.path.join(folder, _TAG)
    if os.path.lexists(os.path.join(folder, "pyvenv.cfg")):
        return False
    try:
        if not stat.S_ISREG(os.lstat(tag).st_mode):
            return False
        with open(tag, "rb") as file:
            return file.read(len(_SIGNATURE)) == _SIGNATURE
    except OSError:
        return False


def _is_cargo_output(folder: str | os.PathLike[str], name: str) -> bool:
    """True for Cargo's ``target``. Cargo leaves no tag when somebody else made the folder. Another folder with a tag can be a part of the project that a test needs."""
    place = os.path.join(folder, name)
    return name.startswith("target") and (is_tagged_cache(place) or os.path.isfile(os.path.join(place, ".rustc_info.json")))


def long_path(path: str | os.PathLike[str], os_name: str = os.name) -> str:
    """The path as Windows takes it when it is longer than 260 characters. Elsewhere it stays as it is."""
    text = os.fspath(path)
    if os_name != "nt" or text.startswith("\\\\?\\"):
        return text
    text = os.path.abspath(text)
    return f"\\\\?\\UNC\\{text[2:]}" if text.startswith("\\\\") else f"\\\\?\\{text}"


def size(path: str | os.PathLike[str]) -> int:
    """Bytes in a folder, or of a file, without following a link. What cannot be read counts as nothing."""
    try:
        info = os.lstat(long_path(path))
    except OSError:
        return 0
    if not stat.S_ISDIR(info.st_mode) or os.path.isjunction(path):
        return info.st_size
    total, waiting = 0, [long_path(path)]
    while waiting:
        try:
            with os.scandir(waiting.pop()) as entries:
                for entry in entries:
                    if entry.is_dir(follow_symlinks=False) and not entry.is_junction():
                        waiting.append(entry.path)
                    else:
                        total += entry.stat(follow_symlinks=False).st_size
        except OSError:
            continue
    return total


def _is_link(entry: os.DirEntry) -> bool:
    return entry.is_symlink() or entry.is_junction()


def _left_out(folder: str, names: list[str]) -> set[str]:
    return {name for name in names if name in EXCLUDES or _is_cargo_output(folder, name)}


class ProjectCopy:
    """One copy of ``source``. ``root`` is the project in it, ``holder`` the folder to delete, ``links`` its package links."""

    def __init__(self, source: Path, parent: str | None, package_source: str | None) -> None:
        self.source = source
        checkout = source
        if package_source:
            checkout = next((p for p in (source, *source.parents) if (p / ".git").exists()), source)
        place = source.relative_to(checkout)
        self.holder, self._lock = _new_holder(parent)
        self.tree = self.holder / _TREE
        self.root = self.tree / place
        self.links: dict[str, str] = {}
        self._until_look, self.used = 0, False
        try:
            shutil.copytree(long_path(source), long_path(self.root), ignore=_left_out, copy_function=self._copy)
            self._above = {}
            if package_source:
                import package_links  # noqa: PLC0415 - sibling tool, needed only for a prepared check

                for above in place.parents:
                    if (checkout / above / "package.json").is_file():
                        self._above[(above / "package.json").as_posix()] = checkout / above / "package.json"
                        shutil.copyfile(checkout / above / "package.json", self.tree / above / "package.json")
                self.links = package_links.link_tree(package_source, self.tree)
            self._before = self._look()
        except BaseException as error:
            self.remove()
            if isinstance(error, OSError) and disk_space.usage(self.holder.parent)[0] < _LOOK_AGAIN:  # full after all
                raise disk_space.NoRoom(f"the drive of {self.holder.parent} is full") from error
            raise

    def _copy(self, source: str, target: str) -> str:
        """Copy one file, and stop before the drive is full."""
        size = os.stat(source).st_size
        if self._until_look <= size:
            disk_space.require(self.holder, size, disk_space.named_reserve())
            self._until_look = _LOOK_AGAIN + size
        self._until_look -= size
        return shutil.copy2(source, target)

    def require_room(self) -> None:
        """Raise ``NoRoom`` when a red test can come from a full drive. Then it says nothing about the mutant.

        A tool that found no room can have deleted what it had begun. So there also has to be room for as much as the copy holds now.
        """
        named = disk_space.named_reserve()
        free, total = disk_space.usage(self.holder)
        floor = max(_LOOK_AGAIN, disk_space.reserve(total, named))
        if free < floor or (named != 0 and free < _PLENTY and free < size(self.holder)):
            raise disk_space.NoRoom(f"a test failed while the drive of {self.holder} had only {disk_space.shown(free)} free, so it proves nothing")

    def _look(self) -> dict[str, tuple]:
        """Every file, folder and link of the copy, with what shows a change. Marked caches are left out, except old test caches."""
        found: dict[str, tuple] = {}
        waiting = [""]
        while waiting:
            rel = waiting.pop()
            with os.scandir(long_path(self.tree / rel)) as entries:
                for entry in entries:
                    name = f"{rel}/{entry.name}" if rel else entry.name
                    if _is_link(entry):
                        found[name] = ("link", os.readlink(entry.path))
                    elif entry.is_dir(follow_symlinks=False):
                        if entry.name not in EXCLUDES and _is_cargo_output(os.path.dirname(entry.path), entry.name):
                            continue
                        found[name] = ("folder",)
                        waiting.append(name)
                    else:
                        info = os.lstat(entry.path)  # on Windows a listing can hold older facts than the file
                        found[name] = ("file", info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_mode)
        return found

    def restore(self) -> bool:
        """Undo what a proof and its test did, apart from build output in marked caches. False: do not use this copy again.

        A file that is copied again gets the present time, so a build tool sees that it changed.
        """
        try:
            now = self._look()
            for name in sorted(now, key=len, reverse=True):
                if self._before.get(name, ("",))[0] == now[name][0]:
                    continue
                if now[name][0] == "link" or self._before.get(name, ("",))[0] == "link":
                    return False
                place = long_path(self.tree / name)
                if now[name][0] == "file":
                    os.unlink(place)
                elif os.path.lexists(place):  # a new folder, perhaps with a cache in it
                    shutil.rmtree(place)
            for name in sorted(self._before):
                if self._before[name] == now.get(name):
                    continue
                if self._before[name][0] == "link":
                    return False
                place = long_path(self.tree / name)
                if self._before[name][0] == "folder":
                    os.makedirs(place, exist_ok=True)
                else:
                    origin = long_path(self._above.get(name) or self.source / (self.tree / name).relative_to(self.root))
                    if os.path.lexists(place):
                        os.chmod(place, 0o600)
                    shutil.copyfile(origin, place)
                    shutil.copymode(origin, place)
            after = self._look()
            same = after.keys() == self._before.keys() and all(
                after[name][0] == self._before[name][0] and (after[name][0] != "file" or after[name][1] == self._before[name][1]) for name in after)
            self._before = after
        except (OSError, ValueError, shutil.Error):
            return False
        return same

    def remove(self) -> bool:
        """Delete the copy: first its package links, one by one, then the folder. False when something could not be deleted."""
        if self.links:
            import package_links  # noqa: PLC0415

            # the test may have replaced a link; the deletion below follows none either
            with contextlib.suppress(OSError, package_links.LinkError):
                package_links.unlink_tree(self.tree, self.links)
        gone = _delete_holder(self.holder, self._lock)
        self._lock = None
        return gone


def _new_holder(parent: str | None) -> tuple[Path, int]:
    """A new folder for a copy and the lock on it. Another start can take a new folder for a dead one until the lock is held; then this tries again."""
    for wait in (0.05, 0.2, 0.5, None):
        holder = Path(tempfile.mkdtemp(prefix=PREFIX, dir=parent))
        try:
            return holder, _lock(holder / _LOCK, make=True)
        except OSError:
            delete_folder(holder, waits=(), quiet=True)
            if wait is None:
                raise
            time.sleep(wait)
    raise AssertionError("not reached")


def _delete_holder(holder: Path, handle: int | None) -> bool:
    """Delete a copy. Its lock file goes last, so that a rest is known as a dead copy. ``handle`` is the held lock, if there is one."""
    gone = not os.path.lexists(holder / _TREE) or delete_folder(holder / _TREE)
    if handle is not None:
        os.close(handle)
    return gone and delete_folder(holder)


def _lock(path: Path, *, make: bool) -> int | None:
    """An open, locked file. It is free again when it is closed, also by the end of its process. None: another one holds it."""
    handle = os.open(path, os.O_RDWR | (os.O_CREAT | os.O_EXCL if make else 0) | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        if fcntl is None:
            msvcrt.locking(handle, msvcrt.LK_NBLCK, 1)
        else:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            if make and not os.path.samestat(os.fstat(handle), os.lstat(path)):
                raise OSError(f"{path} was replaced")
    except OSError:
        os.close(handle)
        if make:
            raise
        return None
    return handle


def delete_folder(folder: Path, waits: tuple[float, ...] = _WAITS, *, quiet: bool = False) -> bool:
    """Delete a folder in one walk, also with read-only files and closed folders in it. No link is followed.

    What stays after all ``waits`` is named on the error output, and the answer is False.
    """
    top = long_path(folder)
    tried: set[str] = set()

    def opened(function, path, error) -> None:
        """Open what is closed and try once more. What cannot be deleted stays, and the others go."""
        if path in tried:
            return
        tried.add(path)
        with contextlib.suppress(OSError):
            for place in (os.path.dirname(path), path):
                if not os.path.islink(place) and Path(place).is_relative_to(top):
                    os.chmod(place, stat.S_IRWXU)
            if function in (os.unlink, os.remove, os.rmdir):
                function(path)
            else:  # a folder that could not be opened
                shutil.rmtree(path, onexc=opened)

    for wait in (*waits, None):  # a program that is just ending, or a virus scanner, keeps a file for a moment
        tried.clear()
        with contextlib.suppress(OSError):
            shutil.rmtree(top, onexc=opened)
        if not os.path.lexists(top):
            return True
        if wait is None:
            break
        time.sleep(wait)
    if not quiet:
        print(f"[kata] a folder could not be deleted: {folder}", file=sys.stderr)
    return False


def clear_dead(parent: str | os.PathLike[str] | None) -> int:
    """Delete the copies in ``parent`` whose process is gone. Returns how many. Everything else is left alone."""
    folder = Path(parent) if parent else Path(tempfile.gettempdir())
    try:
        with os.scandir(folder) as entries:
            found = [Path(entry.path) for entry in entries if entry.name.startswith(PREFIX) and not _is_link(entry) and entry.is_dir(follow_symlinks=False)]
    except OSError:
        return 0
    return sum(_clear(holder) for holder in found)


def _clear(holder: Path) -> bool:
    try:
        if set(os.listdir(holder)) - {_TREE, _LOCK}:
            return False  # Kata puts nothing else there
        try:
            handle = _lock(holder / _LOCK, make=False)
        except FileNotFoundError:
            if time.time() - os.lstat(holder).st_mtime < _ABANDONED:
                return False
        else:
            if handle is None:
                return False
            return _delete_holder(holder, handle)
    except OSError:  # somebody else's
        return False
    return delete_folder(holder)


class Copies:
    """The copies of one list of proofs, at most one for each worker."""

    def __init__(self, parent: str | None, package_source: str | None) -> None:
        self._parent, self._package_source = parent, package_source
        self._known: dict[int, ProjectCopy] = {}
        self._guard = threading.Lock()

    def take(self, slot: int, source: Path) -> ProjectCopy:
        """The copy of worker ``slot``: the one it had, restored, or a new one."""
        with self._guard:
            known = self._known.pop(slot, None)
        if known is not None and not (known.source == source and known.restore()):
            known.remove()
            known = None
        return known or self.new(source)

    def new(self, source: Path) -> ProjectCopy:
        return ProjectCopy(source, self._parent, self._package_source)

    def give(self, slot: int, copy: ProjectCopy) -> None:
        copy.used = True
        with self._guard:
            self._known[slot] = copy

    def close(self) -> None:
        with self._guard:
            known, self._known = list(self._known.values()), {}
        for copy in known:
            copy.remove()

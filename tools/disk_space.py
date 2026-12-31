"""disk_space.py - how much room a drive has, and how much of it Kata leaves alone (bounded-disk B7).

Standard library only, because ``mutation_run`` also runs without the rest of Kata.
"""
from __future__ import annotations

import os
import shutil
from pathlib import Path

#: Names the reserve in GB for a program that Kata starts. ``0`` turns the check off.
VARIABLE = "KATA_MIN_FREE_GB"

#: The exit code of ``mutation_run`` when the drive has too little room.
EXIT = 3

GB = 1_000_000_000
_SHARE, _MOST = 0.05, 20 * GB


def usage(place: str | os.PathLike[str]) -> tuple[int, int]:
    """``(free, total)`` in bytes of the drive that ``place`` is on, or will be on once it is made."""
    known = shutil.disk_usage(_existing(place))
    return known.free, known.total


def same_drive(one: str | os.PathLike[str], other: str | os.PathLike[str]) -> bool:
    return os.stat(_existing(one)).st_dev == os.stat(_existing(other)).st_dev


def _existing(place: str | os.PathLike[str]) -> Path:
    """The folder itself, or the nearest one above it that exists."""
    folder = Path(place).absolute()
    while not folder.exists() and folder != folder.parent:
        folder = folder.parent
    return folder


class NoRoom(Exception):
    """A drive has too little room to go on safely. No ``OSError``, because ``shutil`` would collect that and carry on."""


def reserve(total: int, min_free_gb: float | None = None, expected: int = 0) -> int:
    """Bytes that stay free: ``min_free_gb`` when it is given, otherwise 5% of the drive.

    Never more than 20 GB, and never more than 2 GB and three times ``expected``, the size of what is being made: a small project needs little room.
    """
    return int(min_free_gb * GB) if min_free_gb is not None else min(int(total * _SHARE), _MOST, 2 * GB + 3 * expected)


def named_reserve(environ: os._Environ | dict = os.environ) -> float | None:
    """The reserve that ``KATA_MIN_FREE_GB`` names, or None. A value that is no such number names nothing."""
    try:
        value = float(environ.get(VARIABLE, ""))
    except ValueError:
        return None
    return value if 0 <= value < float("inf") else None


def missing(place: str | os.PathLike[str], need: int, min_free_gb: float | None = None, expected: int = 0) -> int:
    """How many bytes are missing to put ``need`` more on that drive. 0 when there is room, or when the check is off."""
    if min_free_gb == 0:
        return 0
    free, total = usage(place)
    return max(0, need + reserve(total, min_free_gb, expected) - free)


def require(place: str | os.PathLike[str], need: int, min_free_gb: float | None = None) -> None:
    """Raise ``NoRoom`` when ``need`` more bytes would leave less than the reserve."""
    if short := missing(place, need, min_free_gb):
        raise NoRoom(f"the drive of {place} has {shown(usage(place)[0])} free, which is {shown(short)} too little to go on safely")


def shown(size: int) -> str:
    """A size for people, as drives and Finder count it: 1.2 GB is 1,200,000,000 bytes."""
    for unit, name in ((GB, "GB"), (1_000_000, "MB"), (1_000, "kB")):
        if size >= unit:
            return f"{size / unit:.1f} {name}" if size < 10 * unit else f"{size / unit:.0f} {name}"
    return f"{size} bytes"

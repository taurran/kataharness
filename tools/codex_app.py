"""codex_app.py — where the Codex app keeps the program ``codex``.

The app does not put it on ``PATH``, and on Windows its folder has another name after every update of the app. The
installer looks here, so that nobody has to give ``--program-dir`` by hand (codex-host-parity DESIGN L31, AM-116).
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from collections.abc import Callable, Iterable
from pathlib import Path

#: Below a folder of applications on macOS.
_MAC = ("ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS", "Codex.app/Contents/Resources")
#: Fixed text: the app from the Microsoft Store, for this user. Ordinary programs may not list ``WindowsApps``.
_ASK = "Get-AppxPackage OpenAI.Codex | ForEach-Object { $_.InstallLocation }"
_TIMEOUT = 60


def _windows_packages() -> list[str]:
    """The folders of the installed app, as Windows names them. Empty when it is not installed or cannot be asked."""
    system = os.environ.get("SystemRoot", r"C:\Windows")
    program = os.path.join(system, "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
    # Started below PowerShell 7, this one would look for its modules in the wrong folders.
    env = {name: value for name, value in os.environ.items() if name.upper() != "PSMODULEPATH"}
    try:
        done = subprocess.run([program, "-NoProfile", "-NonInteractive", "-Command", _ASK], env=env, stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, errors="replace", timeout=_TIMEOUT, check=False)
    except (OSError, subprocess.SubprocessError):
        return []
    return [line.strip() for line in done.stdout.splitlines() if line.strip()] if done.returncode == 0 else []


def folder(platform: str = sys.platform, applications: Iterable[Path] | None = None, packages: Callable[[], list[str]] = _windows_packages) -> str | None:
    """The folder that holds the app's ``codex``, or None."""
    if platform == "darwin":
        tops = [Path("/Applications"), Path.home() / "Applications"] if applications is None else applications
        places, name = [top / rel for top in tops for rel in _MAC], "codex"
    elif platform == "win32":
        places, name = [Path(package, "app", "resources") for package in reversed(packages())], "codex.exe"
    else:
        return None
    return next((str(place) for place in places if (place / name).is_file()), None)


def program_dirs(platform: str, recorded: list[str], find: Callable[[], str | None] | None = None, path: str | None = None) -> list[str] | None:
    """The folders to record for an install of ``platform`` without ``--program-dir``, or None when they stay as they are.

    A folder that is gone goes, and so does the one of an older app. The app's folder takes its place, unless another
    recorded folder holds ``codex``; one on ``PATH`` does not count then, because it can be an older one (AM-91, AM-95).
    Where no folder went, the app's folder is added for Codex when there is no ``codex`` at all.
    """
    there = [place for place in recorded if os.path.isdir(place)]
    if platform != "codex" and there == recorded and not any(map(_of_the_store, recorded)):
        return None
    app = (find or folder)()
    kept = [place for place in there if not app or place == app or not _of_the_store(place)]
    lost = len(kept) < len(recorded)
    if app and app not in kept and (platform == "codex" or lost) and not any(shutil.which("codex", path=place) for place in kept) \
            and (lost or not _on_path(path)):
        kept.append(app)
    return None if kept == recorded else kept


def _of_the_store(place: str) -> bool:
    return "windowsapps" in place.casefold().replace("\\", "/").split("/")


def _on_path(path: str | None) -> bool:
    """True when ``codex`` is on ``PATH`` as a real program: Windows has a placeholder in ``WindowsApps``."""
    found = shutil.which("codex", path=path)
    return found is not None and not _of_the_store(os.path.dirname(found))

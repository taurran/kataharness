"""fs_atomic.py — shared atomic text-file writer (D159).

A live race investigation (2026-07-12c) reproduced reader corruption — phantom
IndentationError, empty reads, partial reads — against the naive truncate-then-write
(``Path.write_text`` / ``open('w')``), and proved same-directory tmp + ``os.replace``
produces ZERO corruption across 12,606 rewrites.  This module is the ONE shared home
for that pattern, mirroring the two proven in-tree implementations
(``kata_statusline.write_bridge`` and ``kata_host_settings.write_host_settings_atomic``):

    mkstemp in the SAME directory  →  write via os.fdopen  →  os.replace over the
    final name  →  orphan-tmp cleanup on ANY failure.

A reader therefore only ever sees the complete old bytes or the complete new bytes —
never a truncated or half-written file.  The tmp lives beside the destination so the
rename never crosses a filesystem (a cross-device rename is not atomic).

Byte-compatibility note: the file handle is opened WITHOUT a ``newline`` override, so
platform newline translation matches ``Path.write_text`` exactly — converting a
``write_text`` call site to :func:`atomic_write_text` is byte-identical output-wise.

Zero repo-internal dependencies by design. **The invariant is that THIS module stays
stdlib-only** — it is not a constraint on call sites. Importing a dependency-free leaf
FROM a heavy module cannot invert any dependency, so a call site's own import weight is
irrelevant. *(An earlier phrasing named five low-dependency call sites and read as though
leaf-ness were required of callers; that reading would have excluded the gate-critical
writers below, which are exactly the ones that most need atomicity.)*

Call sites, as of the 2026-08-04 burn:
- original five: ``function_model``, ``debug_report``, ``benchmark``, ``iac_apply``,
  ``intent_scaffold``
- the eight gate-critical writers (BURN-A): ``run_result`` (RESULT.json),
  ``contract_gate`` (contract-gate.json), ``gate_emit`` (footprint.json + mutation.json),
  ``grounding_gate`` (grounding.json), ``drift_gate`` (deferred.json + drift reports),
  ``deviation`` (findings.json)

Keep this list current — it is the only place the conversion's coverage is written down.
"""

from __future__ import annotations

import os
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

#: Seconds between the attempts of :func:`patiently`, about two in all.
WAITS = (0.05, 0.1, 0.2, 0.4, 0.6, 0.7)


def patiently(action: Callable[..., Any], *args: Any, os_name: str = os.name, **options: Any) -> Any:
    """Call *action*, and on Windows call it again for about two seconds while it raises ``PermissionError``.

    Windows refuses to rename or replace a file while another program looks at it, for example a virus scanner or a
    reader in another session. That passes. Elsewhere such an error is final and is raised at once.
    """
    for wait in WAITS if os_name == "nt" else ():
        try:
            return action(*args, **options)
        except PermissionError:
            time.sleep(wait)
    return action(*args, **options)


def atomic_write_text(path: Path, text: str, *, encoding: str = "utf-8") -> None:
    """Atomically write *text* to *path* (same-dir tmp + ``os.replace``).

    Drop-in replacement for ``Path(path).write_text(text, encoding=...)`` with the
    same bytes on disk (including platform newline translation) but crash- and
    race-safe: a concurrent reader never observes a partial file, and the previous
    content survives intact if the write fails.

    Args:
        path:     Destination file path.  The parent directory must exist
                  (call sites ``mkdir`` first, exactly as they did for
                  ``write_text``).
        text:     Full text content to write.
        encoding: Text encoding (default ``"utf-8"``, the repo-wide pin).

    Raises:
        OSError: on any I/O failure; the orphan tmp file is removed first and the
            pre-existing destination (if any) is left untouched.
    """
    dest = Path(path)
    fd, tmp_name = tempfile.mkstemp(
        dir=str(dest.parent), prefix=dest.name + ".", suffix=".kata-tmp"
    )
    fd_owned = True  # until os.fdopen takes ownership (adval env-hardening finding 4)
    try:
        fh = os.fdopen(fd, "w", encoding=encoding)
        fd_owned = False
        with fh:
            fh.write(text)
        # mkstemp creates 0600; write_text yields umask-derived (typically 0644).
        # Match write_text on POSIX so the conversion stays drop-in (finding 3).
        # Single-threaded CLI writers only — the momentary umask read is safe here.
        if os.name != "nt":
            umask = os.umask(0)
            os.umask(umask)
            os.chmod(tmp_name, 0o666 & ~umask)
        patiently(os.replace, tmp_name, dest)
    except BaseException:
        if fd_owned:
            try:
                os.close(fd)
            except OSError:
                pass
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise

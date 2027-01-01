"""Cross-platform atomic file persistence primitives for authoritative state.

Writes always go to a uniquely named sibling temporary file, are flushed and
fsynced, then atomically swapped into place with ``os.replace``. A process
crash can therefore leave at most one stale temporary file, never a truncated
or partially written authoritative state document.
"""

from __future__ import annotations

import json
import os
import stat
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator


class AtomicWriteError(RuntimeError):
    """Raised when an atomic state write cannot be completed safely."""


class LedgerLockTimeout(TimeoutError):
    """Raised when an exclusive ledger lock cannot be acquired before timeout."""


def _fsync_directory(parent: Path) -> None:
    if os.name == "nt":
        return
    try:
        fd = os.open(str(parent), os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def atomic_write_bytes(path: Path, data: bytes) -> Path:
    target = Path(path)
    parent = target.parent
    parent.mkdir(parents=True, exist_ok=True)
    existing_mode: int | None = None
    try:
        existing_mode = stat.S_IMODE(target.stat().st_mode)
    except OSError:
        existing_mode = None

    prefix = f".{target.name}."
    fd = -1
    tmp_path = ""
    try:
        fd, tmp_path = tempfile.mkstemp(dir=str(parent), prefix=prefix, suffix=".tmp")
        with os.fdopen(fd, "wb") as handle:
            fd = -1
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        if existing_mode is not None:
            try:
                os.chmod(tmp_path, existing_mode)
            except OSError:
                pass
        os.replace(tmp_path, target)
        tmp_path = ""
        _fsync_directory(parent)
    except OSError as exc:
        raise AtomicWriteError(f"Atomic write failed for {target}: {exc}") from exc
    finally:
        if fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass
        if tmp_path:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
    return target


def atomic_write_text(path: Path, text: str, *, encoding: str = "utf-8") -> Path:
    return atomic_write_bytes(path, text.encode(encoding))


def atomic_write_json(
    path: Path,
    payload: Any,
    *,
    indent: int = 2,
    sort_keys: bool = True,
    ensure_ascii: bool = False,
) -> Path:
    rendered = json.dumps(
        payload,
        indent=indent,
        sort_keys=sort_keys,
        ensure_ascii=ensure_ascii,
    ) + "\n"
    return atomic_write_text(path, rendered)


def _write_lock_metadata(fd: int, path: Path) -> None:
    payload = json.dumps(
        {"pid": os.getpid(), "created_at": time.time(), "path": str(path)},
        sort_keys=True,
    ).encode("utf-8")
    os.write(fd, payload)


def _lock_is_stale(path: Path, stale_after_seconds: float) -> bool:
    if stale_after_seconds <= 0:
        return False
    try:
        age = time.time() - path.stat().st_mtime
    except OSError:
        return False
    return age >= stale_after_seconds


@contextmanager
def file_lock(
    path: Path,
    *,
    timeout_seconds: float = 10.0,
    stale_after_seconds: float = 300.0,
    poll_interval_seconds: float = 0.02,
) -> Iterator[Path]:
    """Acquire an exclusive cross-platform lock file for read-modify-write sections."""
    lock_path = Path(path)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + max(0.0, timeout_seconds)
    acquired = False
    while True:
        try:
            fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            if _lock_is_stale(lock_path, stale_after_seconds):
                try:
                    os.unlink(lock_path)
                except OSError:
                    pass
                continue
            if time.monotonic() >= deadline:
                raise LedgerLockTimeout(f"Timed out acquiring ledger lock {lock_path}")
            time.sleep(poll_interval_seconds)
            continue
        except OSError as exc:
            raise AtomicWriteError(f"Unable to create ledger lock {lock_path}: {exc}") from exc
        try:
            _write_lock_metadata(fd, lock_path)
        finally:
            os.close(fd)
        acquired = True
        break
    try:
        yield lock_path
    finally:
        if acquired:
            try:
                os.unlink(lock_path)
            except FileNotFoundError:
                pass
            except OSError:
                pass


__all__ = [
    "AtomicWriteError",
    "LedgerLockTimeout",
    "atomic_write_bytes",
    "atomic_write_json",
    "atomic_write_text",
    "file_lock",
]

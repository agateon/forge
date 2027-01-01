"""Cross-platform atomic file persistence primitives for authoritative state.

Writes always go to a uniquely named sibling temporary file, are flushed and
fsynced, then atomically swapped into place with ``os.replace``. A process
crash can therefore leave at most one stale temporary file, never a truncated
or partially written authoritative state document.
"""

from __future__ import annotations

import errno
import json
import os
import stat
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

if os.name == "nt":  # pragma: no cover - Windows-only module
    import msvcrt
else:
    import fcntl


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
    existing_size = os.fstat(fd).st_size
    if len(payload) < existing_size:
        payload += b" " * (existing_size - len(payload))
    os.lseek(fd, 0, os.SEEK_SET)
    os.write(fd, payload)


def _file_identity(st: os.stat_result) -> tuple[int, int]:
    return (int(st.st_dev), int(st.st_ino))


def _ensure_lock_byte(fd: int) -> None:
    if os.name != "nt":
        return
    try:
        if os.fstat(fd).st_size == 0:
            os.write(fd, b"\0")
    except OSError:
        pass


def _try_acquire_kernel_lock(fd: int) -> bool:
    if os.name == "nt":
        try:
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            return True
        except OSError as exc:
            if getattr(exc, "winerror", None) in (33, 36) or exc.errno in (
                errno.EACCES,
                errno.EDEADLK,
                errno.EAGAIN,
            ):
                return False
            raise
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except BlockingIOError:
        return False
    except OSError as exc:
        if exc.errno in (errno.EAGAIN, errno.EACCES):
            return False
        raise


def _release_kernel_lock(fd: int) -> None:
    if os.name == "nt":
        try:
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        except OSError:
            pass
        return
    try:
        fcntl.flock(fd, fcntl.LOCK_UN)
    except OSError:
        pass


@contextmanager
def file_lock(
    path: Path,
    *,
    timeout_seconds: float = 10.0,
    stale_after_seconds: float = 300.0,
    poll_interval_seconds: float = 0.02,
) -> Iterator[Path]:
    """Acquire an exclusive cross-platform lock for read-modify-write sections.

    Exclusivity is enforced with kernel-managed advisory file locks (``flock``
    on POSIX, ``msvcrt.locking`` on Windows). A crashed or killed holder has its
    lock released by the kernel automatically, so age-based check-then-unlink
    stale takeover (which could unlink a freshly replaced lock) is never used.
    ``stale_after_seconds`` remains part of the signature for API compatibility.
    """
    lock_path = Path(path)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + max(0.0, timeout_seconds)
    fd = -1
    while True:
        try:
            candidate = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o600)
        except OSError as exc:
            raise AtomicWriteError(f"Unable to open ledger lock {lock_path}: {exc}") from exc
        try:
            _ensure_lock_byte(candidate)
            if _try_acquire_kernel_lock(candidate):
                try:
                    same_file = _file_identity(os.stat(lock_path)) == _file_identity(
                        os.fstat(candidate)
                    )
                except OSError:
                    same_file = False
                if same_file:
                    _write_lock_metadata(candidate, lock_path)
                    fd = candidate
                else:
                    _release_kernel_lock(candidate)
        except OSError as exc:
            _release_kernel_lock(candidate)
            os.close(candidate)
            raise AtomicWriteError(f"Unable to lock ledger {lock_path}: {exc}") from exc
        if fd >= 0:
            break
        os.close(candidate)
        if time.monotonic() >= deadline:
            raise LedgerLockTimeout(f"Timed out acquiring ledger lock {lock_path}")
        time.sleep(poll_interval_seconds)
    try:
        yield lock_path
    finally:
        if fd >= 0:
            if os.name == "nt":
                # Windows refuses deletion while any handle is open; an open
                # contender keeps the file pinned to one inode, so closing
                # before unlinking cannot expose overlapping holders.
                _release_kernel_lock(fd)
                try:
                    os.close(fd)
                except OSError:
                    pass
                try:
                    os.unlink(lock_path)
                except OSError:
                    pass
            else:
                # Unlink while still holding the kernel lock; any contender
                # that already opened this inode detects the replacement via
                # the inode identity check before it can enter the section.
                try:
                    os.unlink(lock_path)
                except OSError:
                    pass
                _release_kernel_lock(fd)
                try:
                    os.close(fd)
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

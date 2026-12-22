"""Cross-platform advisory interprocess file lock: fcntl.flock on POSIX, msvcrt.locking on Windows.

`fcntl` does not exist on Windows; importing it unconditionally made every graph read crash there.
"""

from __future__ import annotations

import os
import time
from collections.abc import Iterator
from contextlib import contextmanager
from types import ModuleType
from typing import IO, Any

_fcntl: ModuleType | None
_msvcrt: ModuleType | None
try:
    import fcntl as _fcntl
except ImportError:  # Windows
    _fcntl = None
try:
    import msvcrt as _msvcrt
except ImportError:  # POSIX
    _msvcrt = None

WINDOWS_LOCK_TIMEOUT_S = 60.0
_WINDOWS_RETRY_S = 0.05


@contextmanager
def locked_file(handle: IO[Any], exclusive: bool = True) -> Iterator[None]:
    """Hold an advisory lock on an open lock-file handle for the duration of the block."""
    if _fcntl is not None:
        _fcntl.flock(handle.fileno(), _fcntl.LOCK_EX if exclusive else _fcntl.LOCK_SH)
        try:
            yield
        finally:
            _fcntl.flock(handle.fileno(), _fcntl.LOCK_UN)
        return
    if _msvcrt is not None:
        # msvcrt has no shared lock: readers take the exclusive 1-byte lock too (correct, slightly stricter).
        fd = handle.fileno()
        deadline = time.monotonic() + WINDOWS_LOCK_TIMEOUT_S
        while True:
            os.lseek(fd, 0, os.SEEK_SET)
            try:
                _msvcrt.locking(fd, _msvcrt.LK_NBLCK, 1)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise TimeoutError(f"could not lock {getattr(handle, 'name', fd)} within {WINDOWS_LOCK_TIMEOUT_S}s")
                time.sleep(_WINDOWS_RETRY_S)
        try:
            yield
        finally:
            os.lseek(fd, 0, os.SEEK_SET)
            _msvcrt.locking(fd, _msvcrt.LK_UNLCK, 1)
        return
    yield  # no locking primitive available: single-process best effort


__all__ = ["locked_file"]

"""file_lock must work without fcntl (Windows): consumer report, every graph read crashed on import fcntl."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from memory_os.core import file_lock
from memory_os.core.storage import FileSystemMemoryStorage


def _fake_msvcrt(fail_first: int = 0):
    calls: list[tuple[str, int]] = []
    state = {"fails": fail_first}

    def locking(fd: int, mode: int, nbytes: int) -> None:
        if mode == fake.LK_NBLCK and state["fails"] > 0:
            state["fails"] -= 1
            raise OSError("locked by another process")
        calls.append(("lock" if mode == fake.LK_NBLCK else "unlock", nbytes))

    fake = SimpleNamespace(LK_NBLCK=2, LK_UNLCK=0, locking=locking)
    return fake, calls


def test_windows_path_locks_and_unlocks_without_fcntl(tmp_path, monkeypatch):
    fake, calls = _fake_msvcrt(fail_first=2)
    monkeypatch.setattr(file_lock, "_fcntl", None)
    monkeypatch.setattr(file_lock, "_msvcrt", fake)
    monkeypatch.setattr(file_lock, "_WINDOWS_RETRY_S", 0)
    with open(tmp_path / ".x.lock", "a+", encoding="utf-8") as fh, file_lock.locked_file(fh, exclusive=False):
        assert calls == [("lock", 1)]  # retried twice while "locked", then acquired
    assert calls == [("lock", 1), ("unlock", 1)]


def test_windows_path_times_out(tmp_path, monkeypatch):
    fake, _ = _fake_msvcrt(fail_first=10**9)
    monkeypatch.setattr(file_lock, "_fcntl", None)
    monkeypatch.setattr(file_lock, "_msvcrt", fake)
    monkeypatch.setattr(file_lock, "_WINDOWS_RETRY_S", 0)
    monkeypatch.setattr(file_lock, "WINDOWS_LOCK_TIMEOUT_S", 0.01)
    with open(tmp_path / ".x.lock", "a+", encoding="utf-8") as fh, pytest.raises(TimeoutError):
        with file_lock.locked_file(fh):
            pass


def test_storage_round_trip_without_fcntl(tmp_path, monkeypatch):
    fake, calls = _fake_msvcrt()
    monkeypatch.setattr(file_lock, "_fcntl", None)
    monkeypatch.setattr(file_lock, "_msvcrt", fake)
    storage = FileSystemMemoryStorage()
    path = tmp_path / "memory" / "nodes.jsonl"
    path.parent.mkdir()
    path.write_text('{"id": "a"}\n', encoding="utf-8")
    assert storage.load_jsonl(path) == [{"id": "a"}]
    assert calls == [("lock", 1), ("unlock", 1)]

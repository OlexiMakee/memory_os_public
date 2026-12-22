"""Reads must work where nothing can be written: read-only mounts and system-wide installs."""

from __future__ import annotations

import builtins
import errno
import json
import os
import sys
from pathlib import Path

import pytest

from memory_os import MemoryOSConfig, MemorySearcher
from memory_os.cli import main
from memory_os.core.budget import BudgetManager
from memory_os.core.disk_guard import DiskGuard
from memory_os.core.storage import FileSystemMemoryStorage


@pytest.fixture
def refuse_lock_writes(monkeypatch):
    real_open = builtins.open

    def install(code: int) -> list[str]:
        opened: list[str] = []

        def fake_open(file, mode="r", *args, **kwargs):
            if str(file).endswith(".lock"):
                if mode != "r":
                    raise OSError(code, os.strerror(code), str(file))
                opened.append(Path(file).name)
            return real_open(file, mode, *args, **kwargs)

        monkeypatch.setattr(builtins, "open", fake_open)
        return opened

    return install


@pytest.mark.parametrize("code", [errno.EACCES, errno.EPERM, errno.EROFS])
def test_read_without_a_lock_file_but_never_write(tmp_path: Path, refuse_lock_writes, code: int) -> None:
    path = tmp_path / "nodes.jsonl"
    path.write_text('{"id": "a"}\n', encoding="utf-8")
    refuse_lock_writes(code)
    storage = FileSystemMemoryStorage()
    assert storage.load_jsonl(path) == [{"id": "a"}]
    with pytest.raises(OSError) as caught:
        storage.append_jsonl(path, {"id": "b"})
    assert caught.value.errno == code
    assert path.read_text(encoding="utf-8") == '{"id": "a"}\n'


def test_existing_lock_file_is_still_honoured(tmp_path: Path, refuse_lock_writes) -> None:
    path = tmp_path / "nodes.jsonl"
    path.write_text('{"id": "a"}\n', encoding="utf-8")
    (tmp_path / ".nodes.jsonl.lock").touch()
    opened = refuse_lock_writes(errno.EACCES)
    assert FileSystemMemoryStorage().load_jsonl(path) == [{"id": "a"}]
    assert opened == [".nodes.jsonl.lock"]


def test_other_errors_are_not_hidden(tmp_path: Path, refuse_lock_writes) -> None:
    path = tmp_path / "nodes.jsonl"
    path.write_text("{}\n", encoding="utf-8")
    refuse_lock_writes(errno.ENOSPC)
    with pytest.raises(OSError, match=os.strerror(errno.ENOSPC)):
        FileSystemMemoryStorage().load_jsonl(path)


@pytest.mark.skipif(sys.platform == "win32", reason="directory permissions do not stop writes on Windows")
@pytest.mark.parametrize("indexed", [True, False])
def test_search_in_a_read_only_project(tmp_path: Path, indexed: bool) -> None:
    if os.geteuid() == 0:
        pytest.skip("root ignores directory permissions")
    (tmp_path / "memory_os.config.json").write_text('{"version": "0.2"}', encoding="utf-8")
    config = MemoryOSConfig(str(tmp_path / "memory_os.config.json"))
    config.memory_dir.mkdir()
    (config.memory_dir / "nodes.jsonl").write_text(
        '{"id": "fact:a", "type": "fact", "summary": "rotate keys", "status": "verified", "trust": "verified"}\n',
        encoding="utf-8",
    )
    if indexed:
        MemorySearcher(config).repository.sync_sqlite()
    for lock in config.memory_dir.glob(".*.lock"):
        lock.unlink()
    locked_down = [config.memory_dir, *config.memory_dir.iterdir(), tmp_path]
    modes = {p: p.stat().st_mode for p in locked_down}
    try:
        for p in locked_down:
            p.chmod(0o555 if p.is_dir() else 0o444)
        searcher = MemorySearcher(config)
        assert (searcher.repository.indexer is not None) == indexed
        assert [n["id"] for n in searcher.search_memory("rotate")] == ["fact:a"]
    finally:
        for p, mode in modes.items():
            p.chmod(mode)


@pytest.mark.skipif(sys.platform == "win32", reason="directory permissions do not stop writes on Windows")
@pytest.mark.parametrize("with_data_dir", [True, False])
def test_diagnostics_in_a_read_only_project(tmp_path: Path, monkeypatch, capsys, with_data_dir: bool) -> None:
    if os.geteuid() == 0:
        pytest.skip("root ignores directory permissions")
    monkeypatch.setattr("memory_os.core.llm_service._discover_ollama_model", lambda host: None)

    def run(*argv: str) -> tuple[int, str]:
        monkeypatch.setattr(sys, "argv", ["memory_os", "--root", str(tmp_path), *argv])
        monkeypatch.setenv("MEMORY_OS_CONFIG_PATH", "")
        code = main()
        return code, capsys.readouterr().out

    assert run("init")[0] == 0
    assert run("sync")[0] == 0
    if with_data_dir:
        (tmp_path / "data").mkdir(exist_ok=True)
    locked_down = [tmp_path, *tmp_path.rglob("*")]
    modes = {p: p.stat().st_mode for p in locked_down}
    try:
        for p in reversed(locked_down):
            p.chmod(0o555 if p.is_dir() else 0o444)
        code, out = run("doctor", "--format", "json")
        assert code == 0
        assert json.loads(out)["ok"] is True
        for argv in (["resources"], ["storage", "advise"], ["budget", "status"]):
            assert run(*argv)[0] == 0, argv
    finally:
        for p in locked_down:
            p.chmod(modes[p])


def test_disk_and_budget_reports_survive_an_unwritable_state_dir(tmp_path: Path, capsys) -> None:
    # A file in place of the directory refuses writes on every platform.
    (tmp_path / "data").write_text("", encoding="utf-8")
    config = MemoryOSConfig(str(tmp_path / "memory_os.config.json"))
    assert DiskGuard(config).snapshot().free_disk_mb > 0
    assert BudgetManager(config).get_remaining() > 0
    assert "cannot save disk guard state" in capsys.readouterr().err

import os
import subprocess
import sys
from pathlib import Path

import pytest

from memory_os import MemoryOSConfig
from memory_os.core import config as config_module
from memory_os.core.process import pid_alive
from memory_os.toolkit.worktree import AgentWorktreeManager


def test_pid_alive_tracks_a_real_process() -> None:
    process = subprocess.Popen([sys.executable, "-c", "input()"], stdin=subprocess.PIPE)
    try:
        assert pid_alive(process.pid)
    finally:
        process.communicate(b"\n")
    assert not pid_alive(process.pid)
    assert pid_alive(os.getpid())
    assert not pid_alive(0)


def test_daemon_status_survives_garbage_pid_file(tmp_path: Path) -> None:
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "daemon.pid").write_text("not-a-pid", encoding="utf-8")
    result = subprocess.run(
        [sys.executable, "-m", "memory_os", "--root", str(tmp_path), "daemon", "status"],
        capture_output=True, encoding="utf-8",
    )
    assert result.returncode == 1
    assert "STOPPED" in result.stdout
    assert "Traceback" not in result.stderr


def test_memory_roots_split_on_platform_separator(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    roots = [tmp_path / "one", tmp_path / "two"]
    for root in roots:
        root.mkdir()
    monkeypatch.setenv("MEMORY_OS_ROOTS", os.pathsep.join(map(str, roots)))
    resolved = MemoryOSConfig(str(tmp_path / "memory_os.config.json")).memory_roots
    assert [r.resolve() for r in roots] == resolved[1:3]


def test_piped_cli_output_is_utf8_under_legacy_locale(tmp_path: Path) -> None:
    result = subprocess.run(
        [sys.executable, "-m", "memory_os", "--root", str(tmp_path), "doctor"],
        capture_output=True, env={**os.environ, "PYTHONIOENCODING": "cp1252"},
    )
    assert b"Traceback" not in result.stderr
    assert "Memory OS Diagnostics" in result.stdout.decode("utf-8")
    assert "✗" in result.stdout.decode("utf-8")


def test_unknown_timezone_warns_once(monkeypatch: pytest.MonkeyPatch) -> None:
    messages: list[str] = []
    monkeypatch.setattr(config_module.logger, "warning", messages.append)
    monkeypatch.setenv("MEMORY_OS_USER_TZ", "Nowhere/Missing")
    config_module._warn_unknown_timezone.cache_clear()
    assert config_module.user_timezone() is not None
    config_module.user_timezone()
    assert len(messages) == 1 and "tzdata" in messages[0]


def test_worktree_patch_keeps_crlf_and_non_utf8_bytes(tmp_path: Path) -> None:
    def git(*args: str) -> None:
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)

    git("init")
    git("config", "user.name", "Test User")
    git("config", "user.email", "test@example.com")
    git("config", "core.autocrlf", "false")
    (tmp_path / ".gitignore").write_bytes(b".agents/\n")
    (tmp_path / "crlf.txt").write_bytes(b"one\r\ntwo\r\n")
    (tmp_path / "legacy.txt").write_bytes(b"caf\xe9\n")
    git("add", "-A")
    git("commit", "-m", "base")

    manager = AgentWorktreeManager(tmp_path)
    worktree = manager.create_worktree("codex", "t1")
    assert worktree is not None
    (worktree / "crlf.txt").write_bytes(b"one\r\nTWO\r\n")
    (worktree / "legacy.txt").write_bytes(b"caf\xe9 \xe8\n")
    assert manager.apply_changes_and_remove(worktree, manager.get_baseline_commit())
    assert (tmp_path / "crlf.txt").read_bytes() == b"one\r\nTWO\r\n"
    assert (tmp_path / "legacy.txt").read_bytes() == b"caf\xe9 \xe8\n"

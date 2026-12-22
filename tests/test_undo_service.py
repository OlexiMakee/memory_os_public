"""Tests for Universal Undo Command (memory_os undo)."""

import json
import argparse
import subprocess
from pathlib import Path
import pytest

from memory_os.core.config import MemoryOSConfig
from memory_os.core.patch import RelationPatch, RelationPatchStore
from memory_os.core.repository import MemoryRepository
from memory_os.core.storage import FileSystemMemoryStorage
from memory_os.modules.undo_service import UndoService
from memory_os.cli_groups.system_cmds import cmd_undo


def _service(root: Path) -> UndoService:
    cfg_path = root / "memory_os.config.json"
    cfg_path.write_text('{"version": "0.1"}', encoding="utf-8")
    return UndoService(MemoryOSConfig(config_path=str(cfg_path)))


def _apply_node_patch(service: UndoService, task_id: str) -> str:
    patch_id = service.patch_store.propose(RelationPatch(
        operation="upsert_node",
        source="",
        target="node_x",
        type="fact",
        domain="test",
        confidence=1.0,
        evidence=[],
        reason="test patch",
        created_by_protocol=0,
        required_verification_protocol=0,
        payload={"node": {"id": "node_x", "type": "fact", "summary": "X"}, "task_id": task_id},
    ))
    service.patch_store.apply(patch_id)
    return patch_id


def test_undo_service_no_target(tmp_path: Path):
    cfg_path = tmp_path / "memory_os.config.json"
    cfg_path.write_text('{"version": "0.1"}', encoding="utf-8")
    config = MemoryOSConfig(config_path=str(cfg_path))
    service = UndoService(config)
    res = service.undo()
    assert res["ok"] is False
    assert "No revertible" in res["error"]


def test_undo_service_dry_run(tmp_path: Path):
    cfg_path = tmp_path / "memory_os.config.json"
    cfg_path.write_text('{"version": "0.1"}', encoding="utf-8")
    config = MemoryOSConfig(config_path=str(cfg_path))
    storage = FileSystemMemoryStorage()
    repo = MemoryRepository(storage, config)
    patch_store = RelationPatchStore(repo)

    patch = RelationPatch(
        operation="upsert_node",
        source="",
        target="test_node_1",
        type="fact",
        domain="test",
        confidence=1.0,
        evidence=[],
        reason="test patch",
        created_by_protocol=0,
        required_verification_protocol=0,
        payload={"node": {"id": "test_node_1", "type": "fact", "summary": "Initial node"}, "task_id": "task-test-1"},
    )
    p_id = patch_store.propose(patch)
    patch_store.apply(p_id)

    service = UndoService(config, repository=repo)
    res = service.undo(task_id="task-test-1", dry_run=True)

    assert res["ok"] is True
    assert res["dry_run"] is True
    assert p_id in res["patches_rolled_back"]

    retrieved = next((p for p in repo.get_patches() if p.id == p_id), None)
    assert retrieved is not None
    assert retrieved.status == "applied"


def test_undo_service_rollback_execution(tmp_path: Path):
    cfg_path = tmp_path / "memory_os.config.json"
    cfg_path.write_text('{"version": "0.1"}', encoding="utf-8")
    config = MemoryOSConfig(config_path=str(cfg_path))
    storage = FileSystemMemoryStorage()
    repo = MemoryRepository(storage, config)
    patch_store = RelationPatchStore(repo)

    patch = RelationPatch(
        operation="upsert_node",
        source="",
        target="test_node_2",
        type="fact",
        domain="test",
        confidence=1.0,
        evidence=[],
        reason="test patch task-100",
        created_by_protocol=0,
        required_verification_protocol=0,
        payload={"node": {"id": "test_node_2", "type": "fact", "summary": "Node 2"}, "task_id": "task-100"},
    )
    p_id = patch_store.propose(patch)
    patch_store.apply(p_id)

    service = UndoService(config, repository=repo)
    res = service.undo(task_id="task-100", dry_run=False)

    assert res["ok"] is True
    assert res["dry_run"] is False
    assert p_id in res["patches_rolled_back"]

    retrieved = next((p for p in repo.get_patches() if p.id == p_id), None)
    assert retrieved is not None
    assert retrieved.status == "rolled_back"

    events = repo.get_events()
    assert any(e.get("event") == "memory.undo" for e in events)


def test_undo_service_dirty_git_workspace(tmp_path: Path, monkeypatch):
    cfg_path = tmp_path / "memory_os.config.json"
    cfg_path.write_text('{"version": "0.1"}', encoding="utf-8")
    config = MemoryOSConfig(config_path=str(cfg_path))
    service = UndoService(config)
    _apply_node_patch(service, "task-dirty")

    monkeypatch.setattr(service, "_is_git_workspace_clean", lambda: False)
    monkeypatch.setattr(service, "_resolve_modified_files_for_task", lambda task_id: ["app.py"])

    res = service.undo(task_id="task-dirty", dry_run=False)
    assert res["ok"] is True
    assert res["git_clean"] is False
    assert res["git_reverted"] is False
    assert "uncommitted" in res["git_error"]


def test_undo_of_unknown_task_leaves_other_patches_alone(tmp_path: Path):
    service = _service(tmp_path)
    patch_id = _apply_node_patch(service, "task-real")

    res = service.undo(task_id="task-typo")

    assert res["ok"] is False and "task-typo" in res["error"]
    patch = next(p for p in service.repository.get_patches() if p.id == patch_id)
    assert patch.status == "applied"


def _git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=root, check=True, capture_output=True, encoding="utf-8"
    ).stdout.strip()


def test_undo_never_reverts_an_unrelated_commit(tmp_path: Path, monkeypatch):
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "config", "user.name", "Test")
    _git(tmp_path, "config", "user.email", "test@example.com")
    service = _service(tmp_path)
    _apply_node_patch(service, "task-graph-only")
    (tmp_path / "work.txt").write_text("one", encoding="utf-8")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "first")
    (tmp_path / "work.txt").write_text("two", encoding="utf-8")
    _git(tmp_path, "commit", "-q", "-am", "unrelated")
    head = _git(tmp_path, "rev-parse", "HEAD")
    monkeypatch.setattr(service, "_is_git_workspace_clean", lambda: True)

    res = service.undo(task_id="task-graph-only")

    assert res["ok"] is True and res["git_reverted"] is False
    assert _git(tmp_path, "rev-parse", "HEAD") == head
    assert (tmp_path / "work.txt").read_text(encoding="utf-8") == "two"


def test_cmd_undo_cli(tmp_path: Path, capsys):
    cfg_path = tmp_path / "memory_os.config.json"
    cfg_path.write_text('{"version": "0.1"}', encoding="utf-8")
    config = MemoryOSConfig(config_path=str(cfg_path))
    storage = FileSystemMemoryStorage()
    repo = MemoryRepository(storage, config)
    patch_store = RelationPatchStore(repo)

    patch = RelationPatch(
        operation="upsert_node",
        source="",
        target="cli_node",
        type="fact",
        domain="cli",
        confidence=1.0,
        evidence=[],
        reason="cli task",
        created_by_protocol=0,
        required_verification_protocol=0,
        payload={"node": {"id": "cli_node", "type": "fact", "summary": "CLI node"}, "task_id": "task-cli"},
    )
    p_id = patch_store.propose(patch)
    patch_store.apply(p_id)

    args = argparse.Namespace(task_id="task-cli", dry_run=True, json=True)
    exit_code = cmd_undo(args, config)

    assert exit_code == 0
    captured = capsys.readouterr()
    data = json.loads(captured.out)
    assert data["ok"] is True
    assert data["dry_run"] is True
    assert p_id in data["patches_rolled_back"]

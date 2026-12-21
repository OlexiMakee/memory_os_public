"""Stability for a git-tracked graph: O(change) patch log, union-merge duplicates, atomic JSON writes."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from memory_os.cli import build_parser
from memory_os.cli_groups.graph_cmds import cmd_graph
from memory_os.core.config import MemoryOSConfig
from memory_os.core.patch import RelationPatch, RelationPatchStore
from memory_os.core.repository import MemoryRepository
from memory_os.core.storage import FileSystemMemoryStorage
from memory_os.modules.lifecycle import LifecycleManager
from memory_os.modules.validator import MemoryValidator


def _root(tmp_path: Path, n_nodes: int = 1000) -> tuple[MemoryOSConfig, MemoryRepository]:
    (tmp_path / "memory").mkdir()
    (tmp_path / "agent_context").mkdir()
    (tmp_path / "README.md").write_text("x", encoding="utf-8")
    (tmp_path / "memory_os.config.json").write_text(
        json.dumps({"version": "0.1", "memory_dir": "memory", "db_path": "memory/memory_os.db"}),
        encoding="utf-8",
    )
    config = MemoryOSConfig(config_path=str(tmp_path / "memory_os.config.json"))
    nodes = [{"id": f"fact:n{i:04d}", "type": "fact", "summary": f"node {i} " + "pad " * 40,
              "evidence": ["README.md"], "status": "verified", "freshness": "2026-01-01T00:00:00+00:00",
              "trust": "verified"} for i in range(n_nodes)]
    edges = [{"source": f"fact:n{i:04d}", "target": f"fact:n{(i + 1) % n_nodes:04d}", "type": "depends_on"}
             for i in range(n_nodes)]
    _write(config.memory_dir / "nodes.jsonl", nodes)
    _write(config.memory_dir / "edges.jsonl", edges)
    _write(config.memory_dir / "events.jsonl", [])
    return config, MemoryRepository(FileSystemMemoryStorage(), config)


def _write(path: Path, rows: list) -> None:
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")


def _read(path: Path) -> list:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _size(path: Path) -> int:
    return path.stat().st_size if path.exists() else 0


def test_supersede_patch_log_growth_is_per_node_not_per_graph(tmp_path):
    config, repo = _root(tmp_path)
    nodes_size = _size(config.memory_dir / "nodes.jsonl")
    patches = config.memory_dir / "patches.jsonl"
    before = _size(patches)

    assert LifecycleManager(config, repo).supersede_nodes(["fact:n0005", "fact:n0006"], "fact:n0007") == 0

    growth = _size(patches) - before
    assert growth < nodes_size / 20
    by_id = {n["id"]: n for n in _read(config.memory_dir / "nodes.jsonl")}
    assert by_id["fact:n0005"]["status"] == "superseded"
    assert by_id["fact:n0006"]["superseded_by"] == "fact:n0007"
    assert by_id["fact:n0008"]["status"] == "verified"


def test_compact_replace_rolls_back_exactly(tmp_path):
    config, repo = _root(tmp_path, n_nodes=50)
    before = _read(config.memory_dir / "nodes.jsonl")
    desired = [dict(n) for n in before if n["id"] != "fact:n0003"]
    desired[10]["summary"] = "changed"
    desired.append({"id": "fact:new", "type": "fact", "summary": "new", "evidence": [], "status": "draft",
                    "freshness": "x", "trust": "unverified"})

    repo.replace_nodes(desired)
    assert _read(config.memory_dir / "nodes.jsonl") == desired
    patch = [p for p in repo.get_patches() if p.operation == "replace_nodes"][-1]
    assert "nodes" not in patch.payload
    assert sorted(c["key"] for c in patch.payload["changes"]) == ["fact:n0003", "fact:n0011", "fact:new"]

    assert RelationPatchStore(repo).rollback(patch.id)
    assert _read(config.memory_dir / "nodes.jsonl") == before


def test_reordering_replace_keeps_full_payload_and_exact_result(tmp_path):
    config, repo = _root(tmp_path, n_nodes=20)
    desired = list(reversed(_read(config.memory_dir / "nodes.jsonl")))
    repo.replace_nodes(desired)
    assert _read(config.memory_dir / "nodes.jsonl") == desired
    patch = [p for p in repo.get_patches() if p.operation == "replace_nodes"][-1]
    assert "nodes" in patch.payload and "changes" not in patch.payload


def test_compact_replace_edges(tmp_path):
    config, repo = _root(tmp_path, n_nodes=30)
    before = _read(config.memory_dir / "edges.jsonl")
    desired = before[:5] + before[6:]
    repo.replace_edges(desired)
    assert _read(config.memory_dir / "edges.jsonl") == desired
    patch = [p for p in repo.get_patches() if p.operation == "replace_edges"][-1]
    assert patch.payload["changes"] == [{"key": ["fact:n0005", "fact:n0006", "depends_on"], "rows": []}]
    assert RelationPatchStore(repo).rollback(patch.id)
    assert _read(config.memory_dir / "edges.jsonl") == before


def test_legacy_single_id_node_diff_still_rolls_back(tmp_path):
    config, repo = _root(tmp_path, n_nodes=5)
    nodes = _read(config.memory_dir / "nodes.jsonl")
    original = dict(nodes[2])
    nodes[2]["summary"] = "edited"
    _write(config.memory_dir / "nodes.jsonl", nodes)
    legacy = RelationPatch(
        operation="update_node", source="", target="fact:n0002", type="fact", domain="", confidence=1.0,
        evidence=[], reason="legacy", created_by_protocol=0, required_verification_protocol=0,
        payload={"updates": {"summary": "edited"},
                 "_rollback": {"node_diff": {"id": "fact:n0002", "rows": [{"index": 2, "row": original}]}}},
        status="applied",
    )
    repo.save_patch(legacy)
    assert RelationPatchStore(repo).rollback(legacy.id)
    assert _read(config.memory_dir / "nodes.jsonl")[2] == original


def test_union_merge_duplicates_are_reported_and_deduped(tmp_path, capsys):
    config, repo = _root(tmp_path, n_nodes=5)
    nodes = _read(config.memory_dir / "nodes.jsonl")
    newer = dict(nodes[1], summary="branch B", freshness="2026-03-01T00:00:00+00:00")
    edges = _read(config.memory_dir / "edges.jsonl")
    _write(config.memory_dir / "nodes.jsonl", nodes + [newer])
    _write(config.memory_dir / "edges.jsonl", edges + [edges[0]])

    validator = MemoryValidator(config)
    errors = validator.validate_nodes() + validator.validate_edges()
    assert any("duplicate id 'fact:n0001'" in e for e in errors)
    assert any("duplicate edge fact:n0000" in e for e in errors)

    args = build_parser().parse_args(["--root", str(tmp_path), "graph", "dedupe", "--json"])
    assert cmd_graph(args, config) == 0
    assert json.loads(capsys.readouterr().out) == {
        "dry_run": False, "duplicate_nodes_removed": 1, "duplicate_edges_removed": 1,
    }
    after = _read(config.memory_dir / "nodes.jsonl")
    assert [n["id"] for n in after] == [n["id"] for n in nodes]
    assert after[1]["summary"] == "branch B"
    assert _read(config.memory_dir / "edges.jsonl") == edges
    assert validator.validate_nodes() == [] and validator.validate_edges() == []


def test_save_json_is_atomic(tmp_path, monkeypatch):
    storage = FileSystemMemoryStorage()
    target = tmp_path / "state.json"
    storage.save_json(target, {"v": 1})

    def boom(*_a, **_k):
        raise KeyboardInterrupt("killed")

    monkeypatch.setattr("memory_os.core.storage.json.dump", boom)
    with pytest.raises(KeyboardInterrupt):
        storage.save_json(target, {"v": 2})
    assert json.loads(target.read_text(encoding="utf-8")) == {"v": 1}

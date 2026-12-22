import json
from pathlib import Path

import pytest

from memory_os.core.config import MemoryOSConfig
from memory_os.core.disk_guard import DiskGuard
from memory_os.core.patch import RelationPatch, RelationPatchStore
from memory_os.core.repository import MemoryRepository
from memory_os.core.storage import FileSystemMemoryStorage


def _repo(root: Path, n_nodes: int = 50, n_edges: int = 200) -> MemoryRepository:
    (root / "memory").mkdir(parents=True)
    (root / "agent_context").mkdir()
    (root / "memory_os.config.json").write_text(
        json.dumps({"version": "0.1", "memory_dir": "memory", "db_path": "memory/memory_os.db"}),
        encoding="utf-8",
    )
    config = MemoryOSConfig(config_path=str(root / "memory_os.config.json"))
    nodes = [{"id": f"fact:n{i}", "type": "fact", "summary": f"node {i}", "evidence": [], "status": "verified"}
             for i in range(n_nodes)]
    edges = [{"source": f"fact:n{i % n_nodes}", "target": f"fact:n{(i // n_nodes + i + 1) % n_nodes}",
              "type": "depends_on", "confidence": 0.5, "evidence": [], "reason": "seed"} for i in range(n_edges)]
    assert len({(e["source"], e["target"]) for e in edges}) == n_edges
    _write(config.memory_dir / "nodes.jsonl", nodes)
    _write(config.memory_dir / "edges.jsonl", edges)
    _write(config.memory_dir / "events.jsonl", [])
    return MemoryRepository(FileSystemMemoryStorage(), config)


def _write(path: Path, rows: list) -> None:
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")


def _read(path: Path) -> list:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _edge(source: str, target: str, **extra) -> dict:
    return {"source": source, "target": target, "type": "depends_on", "confidence": 0.9,
            "evidence": [], "reason": "test", **extra}


def _seed_history(repo: MemoryRepository, rows: int, row_bytes: int) -> None:
    blob = "x" * row_bytes
    with open(repo._get_patches_path(), "w", encoding="utf-8") as handle:
        for i in range(rows):
            handle.write(json.dumps({"operation": "upsert_edge", "payload": {"_rollback": {"edges": [{"pad": blob}]}},
                                     "id": f"hist-{i}", "status": "applied"}) + "\n")


def test_edge_write_does_not_parse_patch_history(tmp_path, monkeypatch):
    repo = _repo(tmp_path)
    _seed_history(repo, rows=5000, row_bytes=2000)
    monkeypatch.setattr(MemoryRepository, "get_patches", lambda self: pytest.fail("history was parsed"))

    parsed_rows = 0
    real_loads = json.loads

    def counting_loads(*args, **kwargs):
        nonlocal parsed_rows
        parsed_rows += 1
        return real_loads(*args, **kwargs)

    monkeypatch.setattr(json, "loads", counting_loads)
    repo.upsert_edge_with_protocol(_edge("fact:n1", "fact:n2"), protocol_level=3)
    monkeypatch.setattr(json, "loads", real_loads)

    assert any(e["source"] == "fact:n1" and e["target"] == "fact:n2" for e in _read(repo._get_edges_path()))
    # Work is counted, not timed: shared CI runners stall for seconds.
    # benchmarks/patch_history_benchmark.py reports the real time.
    assert 0 < parsed_rows < 5000


def test_patch_log_growth_is_independent_of_graph_size(tmp_path):
    small = _repo(tmp_path / "small", n_edges=10)
    large = _repo(tmp_path / "large", n_nodes=1000, n_edges=3000)
    growth = []
    for repo in (small, large):
        repo.upsert_edge_with_protocol(_edge("fact:n3", "fact:n4"), protocol_level=3)
        growth.append(repo._get_patches_path().stat().st_size)
    assert growth[1] < 4096
    assert abs(growth[1] - growth[0]) < 256


def test_rollback_of_new_edge_restores_exact_edges_file(tmp_path):
    repo = _repo(tmp_path)
    before = _read(repo._get_edges_path())
    store = RelationPatchStore(repo)
    patch = repo._make_patch(operation="upsert_edge", source="fact:n1", target="fact:n40", patch_type="depends_on",
                             payload={"edge": _edge("fact:n1", "fact:n40")}, created_by_protocol=3,
                             required_verification_protocol=3)
    assert store.apply(store.propose(patch))
    assert len(_read(repo._get_edges_path())) == len(before) + 1

    assert RelationPatchStore(repo).rollback(patch.id)
    assert _read(repo._get_edges_path()) == before


def test_rollback_of_edge_update_restores_previous_row_in_place(tmp_path):
    repo = _repo(tmp_path)
    before = _read(repo._get_edges_path())
    target = before[17]
    store = RelationPatchStore(repo)
    patch = repo._make_patch(operation="upsert_edge", source=target["source"], target=target["target"],
                             patch_type="depends_on",
                             payload={"edge": _edge(target["source"], target["target"], extra_field="new")},
                             created_by_protocol=3, required_verification_protocol=3)
    assert store.apply(store.propose(patch))
    assert patch.payload["_rollback"]["edge_diff"]["rows"][0]["index"] == 17

    assert store.rollback(patch.id)
    assert _read(repo._get_edges_path()) == before


def test_rollback_of_soft_delete_reinserts_all_matching_rows(tmp_path):
    repo = _repo(tmp_path)
    edges = _read(repo._get_edges_path())
    dup = dict(edges[5], reason="duplicate")
    edges.insert(30, dup)
    _write(repo._get_edges_path(), edges)
    store = RelationPatchStore(repo)
    patch = repo._make_patch(operation="delete_edge_soft", source=dup["source"], target=dup["target"],
                             patch_type="depends_on", created_by_protocol=3, required_verification_protocol=3)
    assert store.apply(store.propose(patch))
    assert len(_read(repo._get_edges_path())) == len(edges) - 2

    assert store.rollback(patch.id)
    assert _read(repo._get_edges_path()) == edges


def test_rollback_of_node_update_restores_exact_node(tmp_path):
    repo = _repo(tmp_path)
    before = _read(repo._get_nodes_path())
    assert repo.update_node("fact:n9", {"summary": "changed", "status": "stale"})
    applied = [p for p in repo.get_patches() if p.operation == "update_node"][0]
    assert applied.payload["_rollback"] == {"node_diff": {"ids": ["fact:n9"], "rows": [{"index": 9, "row": before[9]}]}}

    assert RelationPatchStore(repo).rollback(applied.id)
    assert _read(repo._get_nodes_path()) == before


def test_fresh_store_finds_persisted_patch_lazily(tmp_path):
    repo = _repo(tmp_path)
    _seed_history(repo, rows=50, row_bytes=100)
    store = RelationPatchStore(repo)
    patch = repo._make_patch(operation="update_node", target="fact:n2", payload={"updates": {"summary": "x"}})
    store.propose(patch)

    fresh = RelationPatchStore(repo)
    assert fresh._patches == {}
    found = fresh.get_patch(patch.id)
    assert found is not None and found.status == "pending"
    assert fresh.get_patch("missing-id") is None


def test_compact_keeps_diff_inline_and_archives_full_snapshots(tmp_path):
    repo = _repo(tmp_path)
    _seed_history(repo, rows=3, row_bytes=10)
    repo.upsert_edge_with_protocol(_edge("fact:n1", "fact:n2"), protocol_level=3)

    result = DiskGuard(repo.config).compact_patches(dry_run=False)
    kept = _read(repo._get_patches_path())

    assert result["rollback_archived_records"] == 3
    assert result["archived_records"] == 1
    diff_rows = [r for r in kept if "edge_diff" in r["payload"].get("_rollback", {})]
    assert len(diff_rows) == 1 and diff_rows[0]["status"] == "applied"
    assert all(r["payload"].get("_rollback_archived") for r in kept if r["id"].startswith("hist-"))


def test_compact_dry_run_leaves_files_untouched(tmp_path):
    repo = _repo(tmp_path)
    _seed_history(repo, rows=3, row_bytes=10)
    original = repo._get_patches_path().read_bytes()

    result = DiskGuard(repo.config).compact_patches(dry_run=True)

    assert result["rollback_archived_records"] == 3
    assert repo._get_patches_path().read_bytes() == original
    assert not (repo.config.memory_dir / "archive").exists()

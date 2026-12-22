from __future__ import annotations

import json
import random
import shutil
from pathlib import Path

import pytest

from memory_os.core.config import MemoryOSConfig
from memory_os.core.patch import PatchValidationError, RelationPatchStore
from memory_os.core.storage import FileSystemMemoryStorage
from memory_os.toolkit import link_inferrer
from memory_os.toolkit.link_inferrer import LinkInferrer

WORDS = ["payment", "invoice", "customer", "pipeline", "reporting", "billing", "onboard", "pricing",
         "retention", "forecast", "routing", "compliance", "analytics", "dashboard", "warehouse"]


def _root(tmp_path: Path, nodes: list, edges: list | None = None) -> MemoryOSConfig:
    (tmp_path / "memory").mkdir(parents=True)
    (tmp_path / "agent_context").mkdir()
    (tmp_path / "memory_os.config.json").write_text(
        json.dumps({"version": "0.1", "memory_dir": "memory", "db_path": "memory/memory_os.db",
                    "resource_mode": "quiet"}),
        encoding="utf-8",
    )
    _write(tmp_path / "memory" / "nodes.jsonl", nodes)
    _write(tmp_path / "memory" / "edges.jsonl", edges or [])
    _write(tmp_path / "memory" / "events.jsonl", [])
    return MemoryOSConfig(config_path=str(tmp_path / "memory_os.config.json"))


def _write(path: Path, rows: list) -> None:
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")


def _read(path: Path) -> list:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _graph(n: int, seed: int = 7) -> list:
    rng = random.Random(seed)
    nodes = []
    for i in range(n):
        a, b = rng.sample(WORDS, 2)
        nodes.append({
            "id": f"fact.{a}_{b}.n{i:04d}",
            "type": "fact",
            "summary": " ".join(rng.sample(WORDS, 5)) + f" item {i}",
            "status": "verified",
            "tags": [a],
            "evidence": [],
        })
    return nodes


def test_run_writes_one_patch_tagged_with_run_id(tmp_path):
    config = _root(tmp_path, _graph(60))
    assert LinkInferrer(config).run(method="text", min_score=0.3) == 0

    edges = _read(config.memory_dir / "edges.jsonl")
    patches = _read(config.memory_dir / "patches.jsonl")
    batch = [p for p in patches if p["operation"] == "upsert_edges"]
    assert edges
    assert {p["status"] for p in batch} == {"pending", "applied"}
    assert len({p["id"] for p in batch}) == 1
    run_id = batch[-1]["payload"]["run_id"]
    assert run_id.startswith("link-infer-")
    assert len(batch[-1]["payload"]["edges"]) == len(edges)
    assert len(batch[-1]["payload"]["_rollback"]["edge_diff"]["rows"]) == 0
    events = _read(config.memory_dir / "events.jsonl")
    assert any(e.get("run_id") == run_id and e["event"] == "memory.patch.upsert_edges" for e in events)


def test_killed_run_leaves_no_partial_edges(tmp_path, monkeypatch):
    seed_edges = [{"source": "fact.x", "target": "fact.y", "type": "depends_on"}]
    config = _root(tmp_path, _graph(60), seed_edges)
    edges_path = config.memory_dir / "edges.jsonl"
    original = edges_path.read_bytes()

    real_dumps = json.dumps
    calls = {"n": 0}

    def dying_dumps(obj, *args, **kwargs):
        if isinstance(obj, dict) and "source" in obj and obj.get("origin") == "INFERRED":
            calls["n"] += 1
            if calls["n"] == 5:
                raise KeyboardInterrupt("killed mid-write")
        return real_dumps(obj, *args, **kwargs)

    monkeypatch.setattr("memory_os.core.storage.json.dumps", dying_dumps)
    with pytest.raises(KeyboardInterrupt):
        LinkInferrer(config).run(method="text", min_score=0.3)
    monkeypatch.undo()

    assert calls["n"] == 5
    assert edges_path.read_bytes() == original


def test_run_rollback_removes_exactly_that_run(tmp_path):
    seed_edges = [{"source": "fact.x", "target": "fact.y", "type": "depends_on"}]
    config = _root(tmp_path, _graph(60), seed_edges)
    inferrer = LinkInferrer(config)
    assert inferrer.run(method="text", min_score=0.3) == 0
    patch_id = [p for p in _read(config.memory_dir / "patches.jsonl") if p["operation"] == "upsert_edges"][-1]["id"]

    assert RelationPatchStore(inferrer.repository).rollback(patch_id)
    assert _read(config.memory_dir / "edges.jsonl") == seed_edges


def test_same_graph_gives_same_edges(tmp_path):
    results = []
    for name in ("a", "b"):
        config = _root(tmp_path / name, _graph(80))
        LinkInferrer(config).run(method="cascade", resource_mode="quiet")
        results.append(_read(config.memory_dir / "edges.jsonl"))
    assert results[0] == results[1]


@pytest.mark.parametrize("method", ["text", "cascade"])
def test_scoped_run_touches_only_focus_edges_and_scores_linearly(tmp_path, method, monkeypatch):
    nodes = _graph(1000)
    focus = nodes[123]["id"]
    config = _root(tmp_path, nodes)

    scored = 0

    def counted(func):
        def wrapper(*args, **kwargs):
            nonlocal scored
            scored += 1
            return func(*args, **kwargs)
        return wrapper

    monkeypatch.setattr(link_inferrer, "_text_score", counted(link_inferrer._text_score))
    monkeypatch.setattr(link_inferrer._BM25, "score", counted(link_inferrer._BM25.score))
    assert LinkInferrer(config).run(method=method, resource_mode="quiet", min_score=0.3, focus_nodes=[focus]) == 0

    edges = _read(config.memory_dir / "edges.jsonl")
    assert edges
    assert all(focus in (e["source"], e["target"]) for e in edges)
    # A full run scores about N*N/2 pairs. Counted, not timed: shared CI runners stall for seconds.
    assert 0 < scored <= 3 * len(nodes)


def test_scoped_run_rejects_unknown_node(tmp_path, capsys):
    config = _root(tmp_path, _graph(10))
    assert LinkInferrer(config).run(method="text", focus_nodes=["fact.missing"]) == 2
    assert "fact.missing" in capsys.readouterr().out
    assert _read(config.memory_dir / "edges.jsonl") == []


def test_cascade_skips_knowledge_to_code_links_without_shared_evidence(tmp_path):
    summary = "payment invoice reconciliation retries ledger"
    nodes = [
        {"id": "policy.payment_retries", "type": "policy", "summary": summary, "status": "verified",
         "evidence": ["docs/payments.md"], "tags": ["payment"]},
        {"id": "function:src_billing_py_retry", "type": "function", "summary": summary, "status": "verified",
         "evidence": ["src/billing.py:40"], "tags": ["payment"]},
        {"id": "function:src_payments_py_retry", "type": "function", "summary": summary, "status": "verified",
         "evidence": ["docs/payments.md#L3"], "tags": ["payment"]},
    ] + _graph(20)
    config = _root(tmp_path, nodes)
    LinkInferrer(config).run(method="cascade", resource_mode="quiet")
    pairs = {frozenset((e["source"], e["target"])) for e in _read(config.memory_dir / "edges.jsonl")}

    assert frozenset(("policy.payment_retries", "function:src_billing_py_retry")) not in pairs
    assert frozenset(("policy.payment_retries", "function:src_payments_py_retry")) in pairs


def test_batch_rejects_unknown_edge_type(tmp_path):
    from memory_os.core.repository import MemoryRepository
    config = _root(tmp_path, _graph(5))
    repo = MemoryRepository(FileSystemMemoryStorage(), config)
    with pytest.raises(PatchValidationError):
        repo.upsert_edges_batch([{"source": "a", "target": "b", "type": "no_such_type"}], run_id="r1", protocol_level=9)
    assert _read(config.memory_dir / "edges.jsonl") == []

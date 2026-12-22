"""Re-indexing unchanged sources must not rewrite the graph (consumer report: 196 freshness bumps for 3 new nodes)."""

from __future__ import annotations

import json
from pathlib import Path

from memory_os.core.adapters import DomainAdapterIngestor
from memory_os.core.config import MemoryOSConfig
from memory_os.core.repository import MemoryRepository
from memory_os.core.storage import FileSystemMemoryStorage


def _setup(tmp_path: Path, monkeypatch) -> tuple[DomainAdapterIngestor, MemoryOSConfig]:
    (tmp_path / "memory").mkdir()
    (tmp_path / "agent_context").mkdir()
    (tmp_path / "memory_os.config.json").write_text(
        json.dumps({"version": "0.1", "memory_dir": "memory", "db_path": "memory/memory_os.db"}),
        encoding="utf-8",
    )
    config = MemoryOSConfig(config_path=str(tmp_path / "memory_os.config.json"))
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.py").write_text("import os\n\ndef f():\n    return 1\n", encoding="utf-8")
    (tmp_path / "src" / "b.py").write_text("def g():\n    return 2\n", encoding="utf-8")
    return DomainAdapterIngestor(MemoryRepository(FileSystemMemoryStorage(), config)), config


def _clock(monkeypatch, stamp: str) -> None:
    monkeypatch.setattr("memory_os.core.config.now_local_iso", lambda *_a, **_k: stamp)


def _index(ingestor: DomainAdapterIngestor, root: Path) -> dict:
    return ingestor.ingest_project_tree(source_root=root / "src", project_root=root)


def test_reindex_of_unchanged_sources_is_a_noop(tmp_path, monkeypatch):
    ingestor, config = _setup(tmp_path, monkeypatch)
    _clock(monkeypatch, "2026-01-01T00:00:00+00:00")
    assert _index(ingestor, tmp_path)["storage_patches_applied"] == 2
    files = ["nodes.jsonl", "edges.jsonl", "patches.jsonl"]
    before = {name: (config.memory_dir / name).read_bytes() for name in files}

    _clock(monkeypatch, "2026-02-02T00:00:00+00:00")
    result = _index(ingestor, tmp_path)

    assert result["storage_patches_applied"] == 0
    assert {name: (config.memory_dir / name).read_bytes() for name in files} == before


def test_reindex_after_change_touches_only_new_lines(tmp_path, monkeypatch):
    ingestor, config = _setup(tmp_path, monkeypatch)
    _clock(monkeypatch, "2026-01-01T00:00:00+00:00")
    _index(ingestor, tmp_path)
    nodes_before = (config.memory_dir / "nodes.jsonl").read_text(encoding="utf-8").splitlines()
    edges_before = (config.memory_dir / "edges.jsonl").read_text(encoding="utf-8").splitlines()

    with open(tmp_path / "src" / "b.py", "a", encoding="utf-8") as handle:
        handle.write("\ndef h():\n    return 3\n")
    _clock(monkeypatch, "2026-02-02T00:00:00+00:00")
    _index(ingestor, tmp_path)
    nodes_after = (config.memory_dir / "nodes.jsonl").read_text(encoding="utf-8").splitlines()
    edges_after = (config.memory_dir / "edges.jsonl").read_text(encoding="utf-8").splitlines()

    assert nodes_after[: len(nodes_before)] == nodes_before
    added = [json.loads(line) for line in nodes_after[len(nodes_before):]]
    assert [n["summary"] for n in added] == ["Function h"]
    assert added[0]["freshness"] == "2026-02-02T00:00:00+00:00"
    assert edges_after[: len(edges_before)] == edges_before
    assert len(edges_after) == len(edges_before) + 1


def _multi_emitter_tree(root: Path) -> None:
    docs = root / "src" / "docs"
    docs.mkdir()
    (docs / "README.md").write_text("# Index\n\nSee [plan](plan.md) and [catalog](catalog.md).\n", encoding="utf-8")
    (docs / "plan.md").write_text("# Plan\n\nUses [catalog](catalog.md).\n", encoding="utf-8")
    (docs / "catalog.md").write_text("# Catalog\n\nBack to [index](README.md).\n", encoding="utf-8")
    (root / "src" / "c.py").write_text("import os\nimport typing\n\ndef k():\n    return 0\n", encoding="utf-8")
    (root / "src" / "d.py").write_text("import typing\n\ndef j():\n    return 0\n", encoding="utf-8")


def _nodes_by_id(config: MemoryOSConfig) -> dict:
    lines = (config.memory_dir / "nodes.jsonl").read_text(encoding="utf-8").splitlines()
    return {json.loads(line)["id"]: json.loads(line) for line in lines if line.strip()}


def test_reindex_with_nodes_emitted_by_several_files_is_a_noop(tmp_path, monkeypatch):
    ingestor, config = _setup(tmp_path, monkeypatch)
    _multi_emitter_tree(tmp_path)
    _clock(monkeypatch, "2026-01-01T00:00:00+00:00")
    _index(ingestor, tmp_path)
    files = ["nodes.jsonl", "edges.jsonl", "patches.jsonl"]
    before = {name: (config.memory_dir / name).read_bytes() for name in files}

    _clock(monkeypatch, "2026-02-02T00:00:00+00:00")
    result = _index(ingestor, tmp_path)

    assert result["operations_applied"] == 0
    assert result["storage_patches_applied"] == 0
    assert {name: (config.memory_dir / name).read_bytes() for name in files} == before


def test_indexed_doc_keeps_its_own_node_over_linked_mentions(tmp_path, monkeypatch):
    ingestor, config = _setup(tmp_path, monkeypatch)
    _multi_emitter_tree(tmp_path)
    _clock(monkeypatch, "2026-01-01T00:00:00+00:00")
    _index(ingestor, tmp_path)

    nodes = _nodes_by_id(config)
    catalog = next(n for nid, n in nodes.items() if nid.startswith("file:src-docs-catalog.md"))
    assert catalog["summary"] == "Markdown doc src/docs/catalog.md"
    assert catalog["evidence"] == ["src/docs/catalog.md"]
    typing_node = next(n for nid, n in nodes.items() if nid.startswith("module:typing"))
    assert typing_node["evidence"] == ["src/c.py"]


def test_linked_mention_does_not_overwrite_doc_indexed_in_another_run(tmp_path, monkeypatch):
    ingestor, config = _setup(tmp_path, monkeypatch)
    _multi_emitter_tree(tmp_path)
    (tmp_path / "notes").mkdir()
    (tmp_path / "notes" / "todo.md").write_text("# Todo\n\nRead [plan](../src/docs/plan.md).\n", encoding="utf-8")
    _clock(monkeypatch, "2026-01-01T00:00:00+00:00")
    _index(ingestor, tmp_path)
    plan_id = next(nid for nid in _nodes_by_id(config) if nid.startswith("file:src-docs-plan.md"))
    stored = _nodes_by_id(config)[plan_id]

    _clock(monkeypatch, "2026-02-02T00:00:00+00:00")
    ingestor.ingest_project_tree(source_root=tmp_path / "notes", project_root=tmp_path)

    assert _nodes_by_id(config)[plan_id] == stored


def _three_roots(tmp_path: Path) -> None:
    for root, name in (("scripts", "tool.py"), ("src", "c.py"), ("tests", "test_c.py")):
        (tmp_path / root).mkdir(exist_ok=True)
        (tmp_path / root / name).write_text("from __future__ import annotations\nimport typing\n", encoding="utf-8")


def _index_scope(ingestor: DomainAdapterIngestor, root: Path, scope: str) -> dict:
    return ingestor.ingest_project_tree(source_root=root / scope, project_root=root)


def test_shared_module_does_not_flip_between_source_scopes(tmp_path, monkeypatch):
    """Consumer report: alternating --source roots rewrote module:* evidence + freshness every run."""
    ingestor, config = _setup(tmp_path, monkeypatch)
    _three_roots(tmp_path)
    _clock(monkeypatch, "2026-01-01T00:00:00+00:00")
    for scope in ("src", "scripts", "tests"):
        _index_scope(ingestor, tmp_path, scope)
    typing_node = next(n for nid, n in _nodes_by_id(config).items() if nid.startswith("module:typing"))
    assert typing_node["evidence"] == ["scripts/tool.py"]
    files = ["nodes.jsonl", "edges.jsonl", "patches.jsonl"]
    before = {name: (config.memory_dir / name).read_bytes() for name in files}

    _clock(monkeypatch, "2026-02-02T00:00:00+00:00")
    for scope in ("tests", "src", "scripts", "src"):
        assert _index_scope(ingestor, tmp_path, scope)["storage_patches_applied"] == 0

    assert {name: (config.memory_dir / name).read_bytes() for name in files} == before


def test_in_scope_evidence_is_released_when_import_is_removed(tmp_path, monkeypatch):
    ingestor, config = _setup(tmp_path, monkeypatch)
    _three_roots(tmp_path)
    _clock(monkeypatch, "2026-01-01T00:00:00+00:00")
    for scope in ("scripts", "src"):
        _index_scope(ingestor, tmp_path, scope)
    (tmp_path / "scripts" / "tool.py").write_text("from __future__ import annotations\n", encoding="utf-8")
    (tmp_path / "scripts" / "other.py").write_text("import typing\n", encoding="utf-8")

    _index_scope(ingestor, tmp_path, "scripts")

    typing_node = next(n for nid, n in _nodes_by_id(config).items() if nid.startswith("module:typing"))
    assert typing_node["evidence"] == ["scripts/other.py"]

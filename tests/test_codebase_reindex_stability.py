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

"""Tests for stdlib graph query engine and `memory_os graph` CLI."""

from __future__ import annotations

import json
from pathlib import Path

from memory_os.cli import build_parser
from memory_os.cli_groups.graph_cmds import cmd_graph
from memory_os.core.config import MemoryOSConfig
from memory_os.core.storage import FileSystemMemoryStorage


def _seed_graph(root: Path) -> MemoryOSConfig:
    (root / "memory").mkdir(exist_ok=True)
    (root / "agent_context").mkdir(exist_ok=True)
    (root / "memory_os.config.json").write_text(
        json.dumps({"version": "0.1", "memory_dir": "memory", "db_path": "memory/memory_os.db"}),
        encoding="utf-8",
    )
    config = MemoryOSConfig(config_path=str(root / "memory_os.config.json"))
    storage = FileSystemMemoryStorage()

    nodes = [
        {
            "id": "file:core_hub_py",
            "type": "file",
            "summary": "Core hub module orchestrating pipeline",
            "evidence": ["core/hub.py"],
            "status": "verified",
            "freshness": "2026-01-01T00:00:00Z",
            "trust": "verified",
        },
        {
            "id": "class:core_hub_py_router",
            "type": "class",
            "summary": "Class HubRouter",
            "evidence": ["core/hub.py"],
            "status": "verified",
            "freshness": "2026-01-01T00:00:00Z",
            "trust": "verified",
        },
        {
            "id": "file:app_worker_py",
            "type": "file",
            "summary": "Worker entrypoint",
            "evidence": ["app/worker.py"],
            "status": "verified",
            "freshness": "2026-01-01T00:00:00Z",
            "trust": "verified",
        },
        {
            "id": "table:jobs",
            "type": "table",
            "summary": "SQL table jobs",
            "evidence": ["db/schema.sql"],
            "status": "verified",
            "freshness": "2026-01-01T00:00:00Z",
            "trust": "verified",
        },
        {
            "id": "fact:isolated_note",
            "type": "fact",
            "summary": "Standalone note with zero edges",
            "evidence": ["docs/notes.md"],
            "status": "verified",
            "freshness": "2026-01-01T00:00:00Z",
            "trust": "verified",
        },
        {
            "id": "failed_attempt:hub-retry-deadlock",
            "type": "failed_attempt",
            "summary": "Do not use sync lock inside HubRouter retry loop; causes deadlock",
            "evidence": ["core/hub.py"],
            "status": "draft",
            "freshness": "2026-01-02T00:00:00Z",
            "trust": "unverified",
            "tags": ["deadlock", "hub"],
        },
    ]
    edges = [
        {
            "source": "file:core_hub_py",
            "target": "class:core_hub_py_router",
            "type": "contains",
            "origin": "EXTRACTED",
            "confidence": 1.0,
        },
        {
            "source": "file:app_worker_py",
            "target": "file:core_hub_py",
            "type": "depends_on",
            "origin": "EXTRACTED",
            "confidence": 0.95,
        },
        {
            "source": "class:core_hub_py_router",
            "target": "table:jobs",
            "type": "reads_from",
            "origin": "INFERRED",
            "confidence": 0.8,
        },
    ]
    storage.save_jsonl(config.memory_dir / "nodes.jsonl", nodes)
    storage.save_jsonl(config.memory_dir / "edges.jsonl", edges)
    return config


def test_graph_explain_cli_json_and_warnings(tmp_path: Path, capsys) -> None:
    config = _seed_graph(tmp_path)
    args = build_parser().parse_args(["--root", str(tmp_path), "graph", "explain", "HubRouter", "--json"])
    assert cmd_graph(args, config) == 0

    data = json.loads(capsys.readouterr().out)
    assert data["found"] is True
    assert data["node"]["id"] == "class:core_hub_py_router"
    assert data["in_degree"] == 1
    assert data["out_degree"] == 1
    assert data["incoming_edges"][0]["origin"] == "EXTRACTED"
    assert data["outgoing_edges"][0]["origin"] == "INFERRED"
    assert any(w["id"] == "failed_attempt:hub-retry-deadlock" for w in data["warnings"])

    missing_args = build_parser().parse_args(["--root", str(tmp_path), "graph", "explain", "nonexistent_xyz", "--json"])
    assert cmd_graph(missing_args, config) == 1
    missing = json.loads(capsys.readouterr().out)
    assert missing["found"] is False


def test_graph_path_multi_hop_and_unreachable(tmp_path: Path, capsys) -> None:
    config = _seed_graph(tmp_path)
    args = build_parser().parse_args([
        "--root", str(tmp_path), "graph", "path", "file:app_worker_py", "table:jobs", "--json",
    ])
    assert cmd_graph(args, config) == 0

    data = json.loads(capsys.readouterr().out)
    assert data["found"] is True
    assert data["hops"] == 3
    assert [hop["relation"] for hop in data["path"]] == ["depends_on", "contains", "reads_from"]
    assert [hop["origin"] for hop in data["path"]] == ["EXTRACTED", "EXTRACTED", "INFERRED"]

    unreachable_args = build_parser().parse_args([
        "--root", str(tmp_path), "graph", "path", "file:app_worker_py", "fact:isolated_note", "--json",
    ])
    assert cmd_graph(unreachable_args, config) == 1
    unreachable = json.loads(capsys.readouterr().out)
    assert unreachable["found"] is False
    assert unreachable["path"] == []


def test_graph_report_cli_json(tmp_path: Path, capsys) -> None:
    config = _seed_graph(tmp_path)
    args = build_parser().parse_args(["--root", str(tmp_path), "graph", "report", "--top-n", "3", "--json"])
    assert cmd_graph(args, config) == 0

    report = json.loads(capsys.readouterr().out)
    assert report["total_nodes"] == 6
    assert report["total_edges"] == 3
    assert report["edge_origins"] == {"EXTRACTED": 2, "INFERRED": 1, "UNSPECIFIED": 0}
    assert report["isolated_nodes_count"] == 2
    assert report["god_nodes"][0]["degree"] == 2
    assert report["directory_clusters"]["core"] == 3
    assert report["directory_clusters"]["app"] == 1
    assert report["directory_clusters"]["db"] == 1

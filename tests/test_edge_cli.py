"""Deterministic edge primitives: memory write --relates-to, edge add, edge remove."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from memory_os.cli import build_parser
from memory_os.cli_groups.graph_cmds import cmd_edge
from memory_os.cli_groups.memory_cmds import cmd_memory_write
from memory_os.core.config import MemoryOSConfig
from memory_os.core.patch import RelationPatchStore
from memory_os.core.repository import MemoryRepository
from memory_os.core.storage import FileSystemMemoryStorage
from memory_os.toolkit.edge_ops import parse_relation_spec
from memory_os.toolkit.link_inferrer import LinkInferrer

NODES = [
    {"id": "fact:alpha", "type": "fact", "summary": "alpha", "status": "verified", "evidence": []},
    {"id": "fact:beta", "type": "fact", "summary": "beta", "status": "verified", "evidence": []},
    {"id": "policy.gamma", "type": "policy", "summary": "gamma", "status": "verified", "evidence": []},
]


def _root(tmp_path: Path, edges: list | None = None) -> MemoryOSConfig:
    (tmp_path / "memory").mkdir()
    (tmp_path / "agent_context").mkdir()
    (tmp_path / "memory_os.config.json").write_text(
        json.dumps({"version": "0.1", "memory_dir": "memory", "db_path": "memory/memory_os.db"}),
        encoding="utf-8",
    )
    _write(tmp_path / "memory" / "nodes.jsonl", NODES)
    _write(tmp_path / "memory" / "edges.jsonl", edges or [])
    _write(tmp_path / "memory" / "events.jsonl", [])
    return MemoryOSConfig(config_path=str(tmp_path / "memory_os.config.json"))


def _write(path: Path, rows: list) -> None:
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")


def _read(path: Path) -> list:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _run(func, tmp_path: Path, config: MemoryOSConfig, *argv: str) -> int:
    args = build_parser().parse_args(["--root", str(tmp_path), *argv])
    return func(args, config)


def _keys(config: MemoryOSConfig) -> list:
    return [(e["source"], e["target"], e["type"]) for e in _read(config.memory_dir / "edges.jsonl")]


def test_parse_relation_spec_handles_colons_in_ids():
    assert parse_relation_spec("fact:alpha") == ("fact:alpha", "depends_on")
    assert parse_relation_spec("fact:alpha:contains") == ("fact:alpha", "contains")
    assert parse_relation_spec("policy.gamma:configures") == ("policy.gamma", "configures")
    assert parse_relation_spec("fact:not_a_relation") == ("fact:not_a_relation", "depends_on")


def test_memory_write_relates_to_is_deterministic(tmp_path):
    outputs = []
    for name in ("a", "b"):
        root = tmp_path / name
        root.mkdir()
        config = _root(root)
        rc = _run(cmd_memory_write, root, config, "memory", "write", "--id", "fact:new",
                  "--summary", "new fact", "--evidence", "README.md",
                  "--relates-to", "fact:alpha", "--relates-to", "policy.gamma:contains")
        assert rc == 0
        outputs.append(_keys(config))
    assert outputs[0] == outputs[1] == [
        ("fact:new", "fact:alpha", "depends_on"),
        ("fact:new", "policy.gamma", "contains"),
    ]
    edge = _read(tmp_path / "b" / "memory" / "edges.jsonl")[0]
    assert edge["origin"] == "EXPLICIT" and edge["evidence"] == ["README.md"]


def test_memory_write_rejects_unknown_target_before_writing_node(tmp_path, capsys):
    config = _root(tmp_path)
    rc = _run(cmd_memory_write, tmp_path, config, "memory", "write", "--id", "fact:new",
              "--summary", "new fact", "--evidence", "README.md", "--relates-to", "fact:missing")
    assert rc == 1
    assert "fact:missing" in capsys.readouterr().err
    assert [n["id"] for n in _read(config.memory_dir / "nodes.jsonl")] == [n["id"] for n in NODES]
    assert _keys(config) == []


def test_edge_add_validates_type_nodes_and_protocol(tmp_path, capsys):
    config = _root(tmp_path)
    assert _run(cmd_edge, tmp_path, config, "edge", "add", "fact:alpha", "fact:beta", "--type", "contains") == 0
    assert _run(cmd_edge, tmp_path, config, "edge", "add", "fact:alpha", "fact:nope") == 1
    assert _run(cmd_edge, tmp_path, config, "edge", "add", "fact:alpha", "fact:beta", "--type", "bogus") == 1
    assert _run(cmd_edge, tmp_path, config, "edge", "add", "fact:alpha", "fact:alpha") == 1
    assert _run(cmd_edge, tmp_path, config, "edge", "add", "fact:alpha", "fact:beta", "--type", "caused_by") == 1
    assert "--protocol >= 8" in capsys.readouterr().err
    assert _run(cmd_edge, tmp_path, config, "edge", "add", "fact:alpha", "fact:beta", "--type", "caused_by",
                "--protocol", "8") == 0
    assert _keys(config) == [("fact:alpha", "fact:beta", "contains"), ("fact:alpha", "fact:beta", "caused_by")]


def test_edge_remove_by_key_is_patch_backed_and_rollbackable(tmp_path):
    seed = [
        {"source": "fact:alpha", "target": "fact:beta", "type": "depends_on", "reason": "text-match"},
        {"source": "fact:beta", "target": "policy.gamma", "type": "depends_on", "reason": "bm25:3.0"},
    ]
    config = _root(tmp_path, seed)
    assert _run(cmd_edge, tmp_path, config, "edge", "remove", "fact:alpha", "fact:beta", "--type", "depends_on") == 0
    assert _keys(config) == [("fact:beta", "policy.gamma", "depends_on")]

    patch = [p for p in _read(config.memory_dir / "patches.jsonl") if p["operation"] == "delete_edges"][-1]
    assert patch["status"] == "applied"
    events = _read(config.memory_dir / "events.jsonl")
    assert any(e["event"] == "memory.patch.delete_edges" and e.get("patch_id") == patch["id"] for e in events)

    repo = MemoryRepository(FileSystemMemoryStorage(), config)
    assert RelationPatchStore(repo).rollback(patch["id"])
    assert _read(config.memory_dir / "edges.jsonl") == seed


def test_edge_remove_by_reason_and_dry_run(tmp_path, capsys):
    seed = [
        {"source": "fact:alpha", "target": "fact:beta", "type": "depends_on", "reason": "text-match"},
        {"source": "fact:beta", "target": "policy.gamma", "type": "depends_on", "reason": "text-match"},
        {"source": "policy.gamma", "target": "fact:alpha", "type": "contains", "reason": "explicit"},
    ]
    config = _root(tmp_path, seed)
    assert _run(cmd_edge, tmp_path, config, "edge", "remove", "--reason", "text-match", "--dry-run",
                "--format", "json") == 0
    assert json.loads(capsys.readouterr().out)["count"] == 2
    assert _keys(config) == [(e["source"], e["target"], e["type"]) for e in seed]

    assert _run(cmd_edge, tmp_path, config, "edge", "remove", "--reason", "text-match") == 0
    assert _keys(config) == [("policy.gamma", "fact:alpha", "contains")]


def test_edge_remove_by_run_id_removes_only_that_run(tmp_path, capsys):
    config = _root(tmp_path, [{"source": "fact:alpha", "target": "fact:beta", "type": "depends_on"}])
    assert _run(cmd_edge, tmp_path, config, "edge", "add", "fact:beta", "policy.gamma", "--format", "json") == 0
    run_id = json.loads(capsys.readouterr().out)["run_id"]
    assert _run(cmd_edge, tmp_path, config, "edge", "add", "policy.gamma", "fact:alpha") == 0

    assert _run(cmd_edge, tmp_path, config, "edge", "remove", "--run-id", run_id) == 0
    assert _keys(config) == [("fact:alpha", "fact:beta", "depends_on"), ("policy.gamma", "fact:alpha", "depends_on")]
    assert _run(cmd_edge, tmp_path, config, "edge", "remove", "--run-id", "link-infer-unknown") == 1


def test_edge_remove_needs_a_selector(tmp_path):
    config = _root(tmp_path)
    assert _run(cmd_edge, tmp_path, config, "edge", "remove") == 1
    assert _run(cmd_edge, tmp_path, config, "edge", "remove", "fact:alpha") == 2

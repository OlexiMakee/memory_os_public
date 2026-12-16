"""Unit tests for explicit temporal superseding (--supersedes) and clean search."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path


def _run_cli(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "memory_os", "--root", str(root), *args],
        capture_output=True,
        text=True,
        check=False,
    )


def _load_nodes(root: Path) -> list[dict]:
    nodes_path = root / "memory" / "nodes.jsonl"
    if not nodes_path.exists():
        return []
    return [
        json.loads(line)
        for line in nodes_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def test_memory_write_supersedes_marks_old_node_and_clean_search_hides_it(tmp_path: Path) -> None:
    # 1. Write initial fact
    r1 = _run_cli(
        tmp_path,
        "memory",
        "write",
        "--id",
        "fact:deploy-port-old",
        "--type",
        "fact",
        "--summary",
        "QuantumGateway deploys on port 8080",
    )
    assert r1.returncode == 0, r1.stderr

    # 2. Write superseding fact
    r2 = _run_cli(
        tmp_path,
        "memory",
        "write",
        "--id",
        "fact:deploy-port-new",
        "--type",
        "fact",
        "--summary",
        "QuantumGateway deploys on port 9090",
        "--supersedes",
        "fact:deploy-port-old",
    )
    assert r2.returncode == 0, r2.stderr

    # Old node preserved in nodes.jsonl with status=superseded & superseded_by metadata
    nodes = {n["id"]: n for n in _load_nodes(tmp_path)}
    assert "fact:deploy-port-old" in nodes
    assert nodes["fact:deploy-port-old"]["status"] == "superseded"
    assert nodes["fact:deploy-port-old"]["superseded_by"] == "fact:deploy-port-new"
    assert nodes["fact:deploy-port-old"].get("valid_until")
    assert nodes["fact:deploy-port-new"]["status"] == "draft"

    # Sync to SQLite FTS5 so both SQLite and JSONL search paths are tested
    r_sync = _run_cli(tmp_path, "sync")
    assert r_sync.returncode == 0, r_sync.stderr

    # 3. Default search hides superseded node and returns only new node
    r_search = _run_cli(tmp_path, "search", "QuantumGateway", "--json")
    assert r_search.returncode == 0, r_search.stderr
    hits = json.loads(r_search.stdout)
    hit_ids = [h["id"] for h in hits]
    assert "fact:deploy-port-new" in hit_ids
    assert "fact:deploy-port-old" not in hit_ids

    # 4. --include-superseded returns both new and superseded nodes
    r_all = _run_cli(tmp_path, "search", "QuantumGateway", "--include-superseded", "--json")
    assert r_all.returncode == 0, r_all.stderr
    all_hits = json.loads(r_all.stdout)
    all_ids = [h["id"] for h in all_hits]
    assert "fact:deploy-port-new" in all_ids
    assert "fact:deploy-port-old" in all_ids


def test_memory_write_supersedes_repeatable_and_missing_target_rejected(tmp_path: Path) -> None:
    assert _run_cli(
        tmp_path, "memory", "write", "--id", "fact:old-1", "--summary", "AlphaRouter uses v1"
    ).returncode == 0
    assert _run_cli(
        tmp_path, "memory", "write", "--id", "fact:old-2", "--summary", "AlphaRouter uses v2"
    ).returncode == 0

    # Missing target fails cleanly without writing new node
    r_bad = _run_cli(
        tmp_path,
        "memory",
        "write",
        "--id",
        "fact:bad-new",
        "--summary",
        "AlphaRouter uses v3",
        "--supersedes",
        "fact:nonexistent",
    )
    assert r_bad.returncode != 0
    assert "not found" in r_bad.stderr.lower()
    assert "fact:bad-new" not in {n["id"] for n in _load_nodes(tmp_path)}

    # Repeatable --supersedes marks both old nodes superseded
    r_ok = _run_cli(
        tmp_path,
        "memory",
        "write",
        "--id",
        "fact:new-3",
        "--summary",
        "AlphaRouter uses v3",
        "--supersedes",
        "fact:old-1",
        "--supersedes",
        "fact:old-2",
    )
    assert r_ok.returncode == 0, r_ok.stderr
    nodes = {n["id"]: n for n in _load_nodes(tmp_path)}
    assert nodes["fact:old-1"]["status"] == "superseded"
    assert nodes["fact:old-2"]["status"] == "superseded"
    assert nodes["fact:old-1"]["superseded_by"] == "fact:new-3"
    assert nodes["fact:old-2"]["superseded_by"] == "fact:new-3"


def test_self_supersede_rejected_in_lifecycle_and_cli(tmp_path: Path) -> None:
    import pytest
    from memory_os.core.config import MemoryOSConfig
    from memory_os.modules.lifecycle import LifecycleManager

    assert _run_cli(
        tmp_path, "memory", "write", "--id", "fact:self-node", "--summary", "Original self fact"
    ).returncode == 0

    cfg = MemoryOSConfig(str(tmp_path / "memory_os.config.json"))
    lm = LifecycleManager(cfg)
    with pytest.raises(ValueError, match="cannot supersede itself"):
        lm.supersede_nodes(["fact:self-node"], new_node_id="fact:self-node")

    r_cli = _run_cli(
        tmp_path,
        "memory",
        "write",
        "--id",
        "fact:self-cli",
        "--summary",
        "Self supersede via CLI",
        "--supersedes",
        "fact:self-cli",
    )
    assert r_cli.returncode != 0
    assert "cannot supersede itself" in r_cli.stderr.lower()
    assert "fact:self-cli" not in {n["id"] for n in _load_nodes(tmp_path)}


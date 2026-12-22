"""Tests for Anti-Repeat failed_attempt warnings across write, context build, and warn CLI."""

from __future__ import annotations

import json
from pathlib import Path

from memory_os.cli import build_parser
from memory_os.cli_groups.graph_cmds import cmd_warn
from memory_os.cli_groups.memory_cmds import cmd_memory_write
from memory_os.core.config import MemoryOSConfig
from memory_os.toolkit.context_pack import ContextPackBuilder
from memory_os.modules.validator import MemoryValidator


def _init_repo(root: Path) -> MemoryOSConfig:
    (root / "memory").mkdir(exist_ok=True)
    (root / "agent_context").mkdir(exist_ok=True)
    (root / "src").mkdir(exist_ok=True)
    (root / "src" / "foo.py").write_text(
        "def sync_payments():\n    return 'ok'\n",
        encoding="utf-8",
    )
    (root / "src" / "bar.py").write_text(
        "def unrelated_helper():\n    return 42\n",
        encoding="utf-8",
    )
    (root / "memory_os.config.json").write_text(
        json.dumps({"version": "0.1", "memory_dir": "memory", "db_path": "memory/memory_os.db"}),
        encoding="utf-8",
    )
    return MemoryOSConfig(config_path=str(root / "memory_os.config.json"))


def test_failed_attempt_write_context_warnings_warn_cli_and_supersede(tmp_path: Path, capsys) -> None:
    config = _init_repo(tmp_path)
    parser = build_parser()

    # 1. Record a failed_attempt with --evidence
    write_args = parser.parse_args([
        "--root", str(tmp_path),
        "memory", "write",
        "--type", "failed_attempt",
        "--id", "failed_attempt:payments-wal-lock",
        "--summary", "Using autocommit=False in src/foo.py sync_payments caused SQLite WAL lock contention",
        "--evidence", "src/foo.py", "src/bar.py",
        "--tags", "sqlite,payments",
    ])
    assert cmd_memory_write(write_args, config) == 0
    capsys.readouterr()

    # Validator must accept failed_attempt nodes cleanly
    validator = MemoryValidator(config)
    assert validator.validate_nodes() == []

    # 2. ContextPackBuilder automatically surfaces warnings for overlapping files / query
    pack = ContextPackBuilder(config).build(task="fix sync_payments locking", paths=["src/foo.py"])
    assert "warnings" in pack
    assert any(w["id"] == "failed_attempt:payments-wal-lock" for w in pack["warnings"])
    md = ContextPackBuilder(config).to_markdown(pack)
    assert "## warnings" in md
    assert "failed_attempt:payments-wal-lock" in md

    # 3. `memory_os warn --files src/foo.py --json` surfaces the warning
    warn_args = parser.parse_args(["--root", str(tmp_path), "warn", "--files", "src/foo.py", "--json"])
    assert cmd_warn(warn_args, config) == 0
    warn_payload = json.loads(capsys.readouterr().out)
    assert warn_payload["count"] == 1
    assert warn_payload["warnings"][0]["id"] == "failed_attempt:payments-wal-lock"

    # 4. Superseding the failed_attempt stops it from warning
    sup_args = parser.parse_args([
        "--root", str(tmp_path),
        "memory", "write",
        "--type", "fact",
        "--id", "fact:payments-wal-resolved",
        "--summary", "WAL contention in src/foo.py resolved via busy_timeout=5000",
        "--evidence", "src/foo.py",
        "--supersedes", "failed_attempt:payments-wal-lock",
    ])
    assert cmd_memory_write(sup_args, config) == 0
    capsys.readouterr()

    warn_after_args = parser.parse_args(["--root", str(tmp_path), "warn", "--files", "src/foo.py", "--json"])
    assert cmd_warn(warn_after_args, config) == 0
    warn_after = json.loads(capsys.readouterr().out)
    assert warn_after["count"] == 0
    assert warn_after["warnings"] == []

    pack_after = ContextPackBuilder(config).build(task="fix sync_payments locking", paths=["src/foo.py"])
    assert pack_after["warnings"] == []


def test_stale_failed_attempt_excluded_from_warnings(tmp_path: Path, capsys) -> None:
    from memory_os.core.storage import FileSystemMemoryStorage

    config = _init_repo(tmp_path)
    storage = FileSystemMemoryStorage()
    storage.save_jsonl(
        config.memory_dir / "nodes.jsonl",
        [
            {
                "id": "failed_attempt:stale-wal-note",
                "type": "failed_attempt",
                "summary": "Old stale WAL lock attempt on src/foo.py",
                "evidence": ["src/foo.py"],
                "status": "stale",
                "freshness": "2026-01-01T00:00:00Z",
                "trust": "unverified",
                "tags": ["sqlite"],
            }
        ],
    )

    parser = build_parser()
    warn_args = parser.parse_args(["--root", str(tmp_path), "warn", "--files", "src/foo.py", "--json"])
    assert cmd_warn(warn_args, config) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["count"] == 0
    assert payload["warnings"] == []

    pack = ContextPackBuilder(config).build(task="sync_payments sqlite", paths=["src/foo.py"])
    assert pack["warnings"] == []

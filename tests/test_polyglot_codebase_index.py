"""Tests for polyglot codebase indexing and EXTRACTED vs INFERRED edge origins."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from memory_os.cli import build_parser
from memory_os.cli_groups.spec_cmds import cmd_codebase
from memory_os.core.config import MemoryOSConfig
from memory_os.core.polyglot_adapters import extract_js_ts_symbols
from memory_os.core.safe_id import node_id_slug
from memory_os.core.storage import FileSystemMemoryStorage
from memory_os.modules.validator import MemoryValidator
from memory_os.toolkit.link_inferrer import LinkInferrer


def _make_config(root: Path) -> MemoryOSConfig:
    (root / "memory").mkdir(exist_ok=True)
    (root / "agent_context").mkdir(exist_ok=True)
    (root / "memory_os.config.json").write_text(
        json.dumps({"version": "0.1", "memory_dir": "memory", "db_path": "memory/memory_os.db"}),
        encoding="utf-8",
    )
    return MemoryOSConfig(config_path=str(root / "memory_os.config.json"))


def test_polyglot_auto_root_indexes_non_src_layout_and_skips_junk(tmp_path: Path, capsys) -> None:
    config = _make_config(tmp_path)

    # Non-src layout: core/, app/, db/, docs/, root configs
    (tmp_path / "core").mkdir()
    (tmp_path / "app").mkdir()
    (tmp_path / "db").mkdir()
    (tmp_path / "docs").mkdir()

    (tmp_path / "core" / "engine.py").write_text(
        "import json\n\nclass Engine:\n    pass\n\ndef run_engine():\n    pass\n",
        encoding="utf-8",
    )
    (tmp_path / "app" / "client.ts").write_text(
        "import { api } from './api';\n"
        "export class ApiClient {}\n"
        "export async function fetchOrders() { return []; }\n"
        "export const DEFAULT_TIMEOUT = 5000;\n",
        encoding="utf-8",
    )
    (tmp_path / "db" / "schema.sql").write_text(
        "CREATE TABLE users (id INT PRIMARY KEY);\n"
        "CREATE TABLE orders (id INT PRIMARY KEY, user_id INT REFERENCES users(id));\n",
        encoding="utf-8",
    )
    (tmp_path / "docs" / "architecture.md").write_text(
        "# System Overview\n\n## Data Layer\nSee [schema](../db/schema.sql) and [web](https://example.com).\n",
        encoding="utf-8",
    )
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "demo"\n[tool.pytest]\naddopts = "-q"\n',
        encoding="utf-8",
    )
    (tmp_path / "package.json").write_text(
        json.dumps({"name": "demo-ui", "scripts": {"build": "tsc"}}),
        encoding="utf-8",
    )

    # Ignored dirs and .gitignore targets
    (tmp_path / ".gitignore").write_text("ignored_dir/\n*.generated.ts\n", encoding="utf-8")
    (tmp_path / "venv_auto" / "lib").mkdir(parents=True)
    (tmp_path / "venv_auto" / "lib" / "junk.py").write_text("def junk(): pass\n", encoding="utf-8")
    (tmp_path / "node_modules" / "pkg").mkdir(parents=True)
    (tmp_path / "node_modules" / "pkg" / "index.js").write_text("function dep() {}\n", encoding="utf-8")
    (tmp_path / "ignored_dir").mkdir()
    (tmp_path / "ignored_dir" / "secret.py").write_text("def hidden(): pass\n", encoding="utf-8")
    (tmp_path / "app" / "types.generated.ts").write_text("export class Generated {}\n", encoding="utf-8")

    args = build_parser().parse_args(["--root", str(tmp_path), "codebase", "index", "--format", "json"])
    assert cmd_codebase(args, config) == 0

    report = json.loads(capsys.readouterr().out)
    assert report["source_root"] == "."
    assert report["files_indexed"] == 6

    storage = FileSystemMemoryStorage()
    nodes = storage.load_jsonl(config.memory_dir / "nodes.jsonl")
    edges = storage.load_jsonl(config.memory_dir / "edges.jsonl")

    node_types = {n["type"] for n in nodes}
    assert {"file", "class", "function", "variable", "module", "table", "section", "config"}.issubset(node_types)

    node_ids = {n["id"] for n in nodes}
    users_id = f"table:{node_id_slug('users')}"
    orders_id = f"table:{node_id_slug('orders')}"
    arch_id = f"file:{node_id_slug('docs/architecture.md')}"
    schema_id = f"file:{node_id_slug('db/schema.sql')}"
    assert users_id in node_ids
    assert orders_id in node_ids

    # Junk dirs & .gitignore files must not be indexed
    all_evidence = [ev for n in nodes for ev in n.get("evidence", [])]
    assert not any("venv_auto" in ev or "node_modules" in ev or "ignored_dir" in ev for ev in all_evidence)
    assert not any("types.generated.ts" in ev or "memory_os.config.json" in ev for ev in all_evidence)

    # SQL FK edge orders -> users and Markdown link edge architecture.md -> schema.sql
    assert any(
        e["source"] == orders_id and e["target"] == users_id and e["type"] == "depends_on"
        for e in edges
    )
    assert any(
        e["source"] == arch_id and e["target"] == schema_id and e["type"] == "depends_on"
        for e in edges
    )

    # Every codebase-indexed edge must carry origin == EXTRACTED
    assert edges
    assert all(e.get("origin") == "EXTRACTED" for e in edges)

    # Validator must pass cleanly on the polyglot graph
    validator = MemoryValidator(config)
    assert validator.validate_nodes() == []
    assert validator.validate_edges() == []


def test_extracted_vs_inferred_edge_origins(tmp_path: Path, capsys) -> None:
    config = _make_config(tmp_path)
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "service.py").write_text("import os\n\ndef serve():\n    pass\n", encoding="utf-8")

    args = build_parser().parse_args(["--root", str(tmp_path), "codebase", "index", "--format", "json"])
    assert cmd_codebase(args, config) == 0
    capsys.readouterr()

    # Add two related fact nodes so LinkInferrer creates INFERRED edges
    storage = FileSystemMemoryStorage()
    nodes = storage.load_jsonl(config.memory_dir / "nodes.jsonl")
    nodes.extend([
        {
            "id": "fact:auth.token",
            "type": "fact",
            "summary": "Authentication token validation checks signature expiry and rotation policy.",
            "evidence": ["app/service.py"],
            "status": "verified",
            "freshness": "2026-01-01T00:00:00Z",
            "trust": "verified",
            "tags": ["auth", "security"],
        },
        {
            "id": "fact:auth.token.rotation",
            "type": "fact",
            "summary": "Authentication token rotation policy refreshes signature keys daily.",
            "evidence": ["app/service.py"],
            "status": "verified",
            "freshness": "2026-01-01T01:00:00Z",
            "trust": "verified",
            "tags": ["auth", "security"],
        },
    ])
    storage.save_jsonl(config.memory_dir / "nodes.jsonl", nodes)

    rc = LinkInferrer(config).run(method="cascade", resource_mode="quiet")
    assert rc == 0

    edges = storage.load_jsonl(config.memory_dir / "edges.jsonl")
    origins = {e.get("origin") for e in edges}
    assert "EXTRACTED" in origins
    assert "INFERRED" in origins


def test_js_ts_graceful_fallback_without_tree_sitter(monkeypatch) -> None:
    monkeypatch.setitem(sys.modules, "tree_sitter", None)
    code = (
        "import React from 'react';\n"
        "export class Widget {}\n"
        "export const renderWidget = () => null;\n"
        "export const VERSION = '1.0';\n"
        "function helper() { return 1; }\n"
    )
    symbols = extract_js_ts_symbols(code, ".tsx")
    assert symbols["classes"] == ["Widget"]
    assert "renderWidget" in symbols["functions"]
    assert "helper" in symbols["functions"]
    assert symbols["constants"] == ["VERSION"]
    assert symbols["imports"] == ["react"]


def test_polyglot_skips_oversized_binary_private_and_external_symlinks(tmp_path: Path, capsys) -> None:
    project = tmp_path / "repo"
    project.mkdir()
    outside = tmp_path / "outside.py"
    outside.write_text("def leaked():\n    pass\n", encoding="utf-8")

    config = _make_config(project)
    (project / "app").mkdir()
    (project / "app" / "good.py").write_text("def ok():\n    return 1\n", encoding="utf-8")
    # Oversized (> 1 MiB)
    (project / "app" / "huge.json").write_text('{"k": "' + ("x" * (1024 * 1024 + 32)) + '"}', encoding="utf-8")
    # Binary / NUL byte
    (project / "app" / "binary.py").write_bytes(b"def bad():\x00pass\n")
    # Private / secret path
    (project / "credentials.json").write_text('{"api_key": "super-secret"}', encoding="utf-8")
    # Symlink escaping project root
    (project / "app" / "escape.py").symlink_to(outside)

    args = build_parser().parse_args(["--root", str(project), "codebase", "index", "--format", "json"])
    assert cmd_codebase(args, config) == 0

    report = json.loads(capsys.readouterr().out)
    assert report["files_indexed"] == 1

    storage = FileSystemMemoryStorage()
    nodes = storage.load_jsonl(config.memory_dir / "nodes.jsonl")
    all_evidence = [ev for n in nodes for ev in n.get("evidence", [])]
    assert any("app/good.py" in ev for ev in all_evidence)
    assert not any("huge.json" in ev for ev in all_evidence)
    assert not any("binary.py" in ev for ev in all_evidence)
    assert not any("credentials.json" in ev for ev in all_evidence)
    assert not any("escape.py" in ev or "outside.py" in ev for ev in all_evidence)


def test_polyglot_markdown_cyrillic_headings_pass_validate(tmp_path: Path, capsys) -> None:
    from memory_os.cli_groups.system_cmds import cmd_validate
    from memory_os.core.safe_id import validate_safe_node_id

    config = _make_config(tmp_path)
    (tmp_path / "agent_context").mkdir(exist_ok=True)
    (tmp_path / "agent_context" / "task_capsules.jsonl").write_text("", encoding="utf-8")
    (tmp_path / "docs").mkdir()
    # external-input matcher: test fixture emulating non-ASCII Markdown headings
    (tmp_path / "docs" / "architecture_plan.md").write_text(
        "# 1. Ключові принципи\n\n"
        "## Архітектура системи\n\n"
        "## Архітектура безпеки\n\n"
        "### Огляд API\n",
        encoding="utf-8",
    )

    args = build_parser().parse_args(["--root", str(tmp_path), "codebase", "index", "--format", "json"])
    assert cmd_codebase(args, config) == 0
    capsys.readouterr()

    storage = FileSystemMemoryStorage()
    nodes = storage.load_jsonl(config.memory_dir / "nodes.jsonl")
    section_nodes = [n for n in nodes if n.get("type") == "section"]
    assert len(section_nodes) == 4
    section_ids = [n["id"] for n in section_nodes]
    assert len(set(section_ids)) == 4
    for node in nodes:
        validate_safe_node_id(node["id"])
        assert node["id"].isascii()

    val_args = build_parser().parse_args(["--root", str(tmp_path), "validate"])
    assert cmd_validate(val_args, config) == 0

"""Unit tests for SecurityScanner secret and env-file path detection."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from memory_os.core.config import MemoryOSConfig
from memory_os.core.security_scan import SecurityScanner, is_sensitive_env_path


def _make_repo(tmp_path: Path) -> MemoryOSConfig:
    (tmp_path / "memory").mkdir()
    (tmp_path / "agent_context").mkdir()
    (tmp_path / "memory" / "nodes.jsonl").write_text("", encoding="utf-8")
    (tmp_path / "memory" / "edges.jsonl").write_text("", encoding="utf-8")
    (tmp_path / "memory" / "events.jsonl").write_text("", encoding="utf-8")
    (tmp_path / "agent_context" / "task_capsules.jsonl").write_text("", encoding="utf-8")
    cfg_path = tmp_path / "memory_os.config.json"
    cfg_path.write_text(
        json.dumps({"memory_dir": "memory", "db_path": "memory/memory_os.db"}),
        encoding="utf-8",
    )
    return MemoryOSConfig(str(cfg_path))


@pytest.mark.parametrize(
    "path_val",
    [
        ".env.example",
        ".env.sample",
        ".env.template",
        ".env.dist",
        "config/.env.example",
        "deploy/.env.template",
        ".env.EXAMPLE",
        ".env.example:1-10",
    ],
)
def test_env_template_files_do_not_trigger_finding(tmp_path: Path, path_val: str):
    config = _make_repo(tmp_path)
    node = {
        "id": "fact:env-template",
        "summary": f"Documented env template {path_val}",
        "evidence": [path_val],
        "path": path_val,
    }
    (tmp_path / "memory" / "nodes.jsonl").write_text(json.dumps(node) + "\n", encoding="utf-8")

    result = SecurityScanner(config).scan(profile="default")
    assert result["findings"] == []
    assert is_sensitive_env_path(path_val) is False


@pytest.mark.parametrize(
    "path_val",
    [
        ".env",
        ".env.local",
        ".env.prod",
        ".env.production",
        ".env.staging",
        ".env.development",
        "config/.env",
        "config/.env.prod",
        ".env.example.local",
        "prod.env",
    ],
)
def test_real_env_files_trigger_env_file_in_path(tmp_path: Path, path_val: str):
    config = _make_repo(tmp_path)
    node = {
        "id": "fact:env-leak",
        "summary": "Referenced real env file",
        "evidence": [path_val],
    }
    (tmp_path / "memory" / "nodes.jsonl").write_text(json.dumps(node) + "\n", encoding="utf-8")

    result = SecurityScanner(config).scan(profile="default")
    patterns = [f"{f['category']}/{f['pattern']}" for f in result["findings"]]
    assert "secret/env_file_in_path" in patterns
    assert is_sensitive_env_path(path_val) is True


def test_raw_text_line_allows_template_and_blocks_real_env(tmp_path: Path):
    config = _make_repo(tmp_path)
    scanner = SecurityScanner(config)

    safe_findings = scanner._scan_line("evidence: .env.example and .env.sample and .env.template", "notes.md", 1)
    assert safe_findings == []

    unsafe_findings = scanner._scan_line("evidence: copied .env.example to config/.env", "notes.md", 2)
    assert any(f["category"] == "secret" and f["pattern"] == "env_file_in_path" for f in unsafe_findings)


def test_template_evidence_still_blocks_real_secret_value(tmp_path: Path):
    config = _make_repo(tmp_path)
    node = {
        "id": "fact:template-with-real-key",
        "summary": "leaked key AKIAIOSFODNN7EXAMPLE in .env.example",
        "evidence": [".env.example"],
    }
    (tmp_path / "memory" / "nodes.jsonl").write_text(json.dumps(node) + "\n", encoding="utf-8")

    result = SecurityScanner(config).scan(profile="default")
    patterns = [f"{f['category']}/{f['pattern']}" for f in result["findings"]]
    assert "secret/env_file_in_path" not in patterns
    assert "secret/aws_access_key" in patterns


def test_scan_of_plain_text_is_silent(tmp_path: Path, capsys):
    scanner = SecurityScanner(_make_repo(tmp_path))
    assert scanner._scan_line("# Just a heading, not JSON", "README.md", 1) == []
    assert capsys.readouterr().err == ""

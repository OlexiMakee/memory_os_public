"""Unit tests for AgentHealthProbe."""

import json
import time
import pytest
from pathlib import Path
from memory_os.toolkit.agent_health import AgentHealthProbe


def test_agent_health_probe_basic(tmp_path: Path):
    registry_dir = tmp_path / "agent_context" / "agents"
    registry_dir.mkdir(parents=True, exist_ok=True)
    registry_file = registry_dir / "registry.toml"
    registry_file.write_text(
        """
[agent.shell]
kind = "shell"
command = ["bash"]

[agent.missing_cli]
kind = "cli_agent"
command = ["non_existent_binary_12345"]
""",
        encoding="utf-8",
    )

    probe = AgentHealthProbe(tmp_path)
    results = probe.check_all(force=True)

    assert "shell" in results
    assert results["shell"]["status"] == "ok"
    assert "missing_cli" in results
    assert results["missing_cli"]["status"] == "missing_binary"


def test_agent_health_probe_caching(tmp_path: Path):
    registry_dir = tmp_path / "agent_context" / "agents"
    registry_dir.mkdir(parents=True, exist_ok=True)
    registry_file = registry_dir / "registry.toml"
    registry_file.write_text(
        """
[agent.shell]
kind = "shell"
command = ["bash"]
""",
        encoding="utf-8",
    )

    probe = AgentHealthProbe(tmp_path)
    res1 = probe.check("shell", ttl=60, force=True)
    assert res1["status"] == "ok"

    cache_file = tmp_path / "agent_context" / "agents" / "health_cache.json"
    assert cache_file.exists()

    res2 = probe.check("shell", ttl=60, force=False)
    assert res2["ts"] == res1["ts"]

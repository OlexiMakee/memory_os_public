import pytest

from memory_os.toolkit import agent_registry
from memory_os.toolkit.agent_registry import AgentRegistryLoadError, load_agent_registry


def _write_registry(root, text: str) -> None:
    path = root / "agent_context" / "agents" / "registry.toml"
    path.parent.mkdir(parents=True)
    path.write_text(text, encoding="utf-8")


def test_load_agent_registry_preserves_declaration_order(tmp_path):
    _write_registry(
        tmp_path,
        """
[agent.codex]
kind = "cli_agent"

[agent.agy]
kind = "cli_agent"
""",
    )

    registry = load_agent_registry(tmp_path)

    assert list(registry["agent"]) == ["codex", "agy"]


def test_load_agent_registry_can_fall_back_to_main_root(tmp_path, monkeypatch):
    main_root = tmp_path / "main"
    project_root = tmp_path / "project"
    _write_registry(main_root, '[agent.claude]\nkind = "cli_agent"\n')
    monkeypatch.setattr(agent_registry, "_main_repo_root", lambda: main_root)

    registry = load_agent_registry(project_root, fallback_to_main=True)

    assert registry["agent"]["claude"]["kind"] == "cli_agent"


def test_load_agent_registry_reports_malformed_toml_in_strict_mode(tmp_path):
    _write_registry(tmp_path, "[agent.codex\n")

    assert load_agent_registry(tmp_path) == {}
    with pytest.raises(AgentRegistryLoadError, match="Cannot load agent registry"):
        load_agent_registry(tmp_path, strict=True)

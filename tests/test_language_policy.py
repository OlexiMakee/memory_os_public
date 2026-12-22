"""Unit tests for [CR-LANG] language_policy propagation and memory write enforcement."""

from __future__ import annotations

import json
from pathlib import Path

from memory_os.cli import build_parser
from memory_os.cli_groups.memory_cmds import cmd_memory_write
from memory_os.cli_groups.system_cmds import cmd_init, cmd_integrate
from memory_os.core.config import MemoryOSConfig
from memory_os.toolkit.context_pack import ContextPackBuilder


def _init_project(tmp_path: Path) -> MemoryOSConfig:
    init_args = build_parser().parse_args(["--root", str(tmp_path), "init"])
    cfg_path = str(tmp_path / "memory_os.config.json")
    assert cmd_init(init_args, MemoryOSConfig(cfg_path)) == 0
    return MemoryOSConfig(cfg_path)


def test_init_and_integrate_propagate_cr_lang_by_default(tmp_path: Path) -> None:
    config = _init_project(tmp_path)
    assert config.language_policy == "en-telegraphic"

    cfg_raw = json.loads((tmp_path / "memory_os.config.json").read_text(encoding="utf-8"))
    assert cfg_raw["language_policy"] == "en-telegraphic"

    constitution = (tmp_path / "agent_context" / "CONSTITUTION.md").read_text(encoding="utf-8")
    assert "[CR-LANG]" in constitution
    assert "telegraphic, token-optimized English" in constitution

    int_args = build_parser().parse_args(["--root", str(tmp_path), "integrate"])
    assert cmd_integrate(int_args, config) == 0
    agents_md = (tmp_path / "AGENTS.md").read_text(encoding="utf-8")
    assert "[CR-LANG]" in agents_md


def test_context_pack_surfaces_language_policy(tmp_path: Path) -> None:
    config = _init_project(tmp_path)
    builder = ContextPackBuilder(config)
    pack = builder.build(task="Refactor auth module")
    assert pack["language_policy"] == "en-telegraphic"

    md = builder.to_markdown(pack)
    assert "[CR-LANG] language_policy=en-telegraphic" in md


def test_memory_write_allows_localized_entries_by_default_and_warns_in_en_warn(tmp_path: Path, capsys) -> None:
    config = _init_project(tmp_path)

    # external-input matcher: test fixture emulating localized memory entry
    uk_args = build_parser().parse_args([
        "--root", str(tmp_path), "memory", "write",
        "--type", "fact", "--summary", "Локалізована нотатка клієнта",
    ])
    assert cmd_memory_write(uk_args, config) == 0
    captured_default = capsys.readouterr()
    assert "Warning [CR-LANG]" not in captured_default.err
    assert "Error [CR-LANG]" not in captured_default.err

    cfg_path = tmp_path / "memory_os.config.json"
    cfg_data = json.loads(cfg_path.read_text(encoding="utf-8"))
    cfg_data["language_policy"] = "en-warn"
    cfg_path.write_text(json.dumps(cfg_data), encoding="utf-8")
    warn_config = MemoryOSConfig(str(cfg_path))

    uk_warn_args = build_parser().parse_args([
        "--root", str(tmp_path), "memory", "write",
        "--type", "fact", "--summary", "Друга локалізована нотатка клієнта",
    ])
    assert cmd_memory_write(uk_warn_args, warn_config) == 0
    captured_warn = capsys.readouterr()
    assert "Warning [CR-LANG]" in captured_warn.err


def test_memory_write_blocks_under_en_strict_unless_override(tmp_path: Path, capsys) -> None:
    _init_project(tmp_path)
    cfg_path = tmp_path / "memory_os.config.json"
    cfg_data = json.loads(cfg_path.read_text(encoding="utf-8"))
    cfg_data["language_policy"] = "en-strict"
    cfg_path.write_text(json.dumps(cfg_data), encoding="utf-8")
    config = MemoryOSConfig(str(cfg_path))

    # external-input matcher: test fixture emulating non-English summary under strict mode
    blocked_args = build_parser().parse_args([
        "--root", str(tmp_path), "memory", "write",
        "--type", "fact", "--summary", "Кириличний опис у строгому режимі",
    ])
    assert cmd_memory_write(blocked_args, config) == 1
    captured_err = capsys.readouterr().err
    assert "Error [CR-LANG]" in captured_err

    override_args = build_parser().parse_args([
        "--root", str(tmp_path), "memory", "write",
        "--type", "fact", "--summary", "Кириличний виняток", "--allow-non-ascii",
    ])
    assert cmd_memory_write(override_args, config) == 0
    captured_ok = capsys.readouterr()
    assert "Error [CR-LANG]" not in captured_ok.err
    assert "recorded fact:node-" in captured_ok.out

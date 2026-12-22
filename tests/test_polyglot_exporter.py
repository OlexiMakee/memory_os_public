import os

import pytest

from memory_os.modules.exporter import PolyglotExporter


def test_draft_node_does_not_materialize_agent_facing_files(tmp_path):
    exporter = PolyglotExporter(tmp_path)

    exporter.export_node(
        "rule:draft",
        "rule",
        "Never apply an unverified rule.",
        ["evidence.md"],
        status="draft",
    )

    assert not (tmp_path / ".cursor" / "rules" / "rule__draft.mdc").exists()
    assert not (tmp_path / ".claude" / "skills" / "rule__draft.md").exists()
    assert not (tmp_path / "agent_context" / "knowledge" / "rule__draft").exists()


def test_verified_node_materializes_all_agent_facing_files(tmp_path):
    exporter = PolyglotExporter(tmp_path)

    exporter.export_node(
        "rule:verified",
        "rule",
        "Apply only after verification.",
        ["evidence.md"],
        status="verified",
    )

    assert (tmp_path / ".cursor" / "rules" / "rule__verified.mdc").exists()
    assert (tmp_path / ".claude" / "skills" / "rule__verified.md").exists()
    assert (tmp_path / "agent_context" / "knowledge" / "rule__verified").is_dir()


def test_export_replaces_file_with_old_colon_name(tmp_path, monkeypatch):
    if os.name == "nt":
        pytest.skip("':' cannot appear in a Windows file name")
    old = tmp_path / ".claude" / "skills" / "rule:verified.md"
    old.parent.mkdir(parents=True)
    old.write_text("old export", encoding="utf-8")
    PolyglotExporter(tmp_path).export_node("rule:verified", "rule", "Summary.", [], status="verified")
    assert [p.name for p in old.parent.iterdir()] == ["rule__verified.md"]

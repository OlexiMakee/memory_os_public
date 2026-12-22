"""session verify/stamp: handoff claims are checked against git, never trusted."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from memory_os import cli as mos_cli
from memory_os.toolkit import session_state as ss


def _git(root: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=root, check=True, capture_output=True, text=True).stdout.strip()


def _handshake(branch: str = "main", extra: str = "") -> str:
    return ss.HANDSHAKE_TEMPLATE.replace("name: `main`", f"name: `{branch}`") + extra


@pytest.fixture()
def repo(tmp_path: Path) -> Path:
    _git(tmp_path, "init", "-q", "-b", "main")
    _git(tmp_path, "config", "user.email", "t@example.invalid")
    _git(tmp_path, "config", "user.name", "t")
    _git(tmp_path, "config", "commit.gpgsign", "false")
    (tmp_path / "app.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "agent_context").mkdir()
    (tmp_path / ss.HANDSHAKE_REL).write_text(_handshake(), encoding="utf-8")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "init")
    return tmp_path


def _commit_all(root: Path, msg: str) -> None:
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", msg)


def test_stamp_then_verify_ok(repo: Path) -> None:
    state = ss.stamp(repo, status="in_progress", next_action="`pytest -q`: green", risk_level=2)
    assert state["branch"] == "main" and state["last_verified_commit"] == _git(repo, "rev-parse", "HEAD")
    _commit_all(repo, "handoff")
    report = ss.verify(repo)
    assert report["ok"], report
    assert report["next_action"] == "`pytest -q`: green"


def test_missing_state_fails(repo: Path) -> None:
    report = ss.verify(repo)
    assert not report["ok"] and "missing" in report["errors"][0]


def test_unknown_commit_is_error_or_warning(repo: Path) -> None:
    ss.stamp(repo)
    state = ss.load_state(repo)
    assert state is not None
    ss.write_state(repo, {**state, "last_verified_commit": "0" * 40})
    assert any("not found" in e for e in ss.verify(repo)["errors"])
    relaxed = ss.verify(repo, allow_unreachable=True)
    assert relaxed["ok"] and any("not found" in w for w in relaxed["warnings"])


def test_non_ancestor_commit_is_error(repo: Path) -> None:
    _git(repo, "checkout", "-q", "-b", "side")
    (repo / "side.py").write_text("y = 2\n", encoding="utf-8")
    _commit_all(repo, "side")
    side_head = _git(repo, "rev-parse", "HEAD")
    _git(repo, "checkout", "-q", "main")
    ss.stamp(repo)
    state = ss.load_state(repo)
    assert state is not None
    ss.write_state(repo, {**state, "last_verified_commit": side_head})
    assert any("not an ancestor" in e for e in ss.verify(repo)["errors"])


def test_schema_and_completed_with_blockers(repo: Path) -> None:
    ss.stamp(repo)
    state = ss.load_state(repo)
    assert state is not None
    ss.write_state(repo, {**state, "status": "completed", "blockers": ["waiting on keys"], "risk_level": 9})
    errors = ss.verify(repo)["errors"]
    assert any("blockers are listed" in e for e in errors) and any("risk_level" in e for e in errors)
    with pytest.raises(ValueError):
        ss.stamp(repo, status="done")


def test_verification_needs_a_result(repo: Path) -> None:
    ss.stamp(repo)
    state = ss.load_state(repo)
    assert state is not None
    ss.write_state(repo, {**state, "verification": {"pytest": " "}})
    assert any("not run" in e for e in ss.verify(repo)["errors"])


def test_handshake_sections_branch_and_phrases(repo: Path) -> None:
    ss.stamp(repo)
    (repo / ss.HANDSHAKE_REL).write_text("# Handoff\n\n## Status\n- done\n", encoding="utf-8")
    errors = ss.verify(repo)["errors"]
    assert sum("missing section" in e for e in errors) == len(ss.REQUIRED_SECTIONS) - 1
    (repo / ss.HANDSHAKE_REL).write_text(
        _handshake("feat/x", "\n- [x] refactor done, should work\n"), encoding="utf-8")
    report = ss.verify(repo)
    assert any("contradicts state.branch" in e for e in report["errors"])
    assert any("unverified phrase" in w for w in report["warnings"])


def test_ticked_item_without_evidence_warns(repo: Path) -> None:
    ss.stamp(repo)
    text = _handshake().replace("- [x] <item> (evidence: `path`, #PR, or commit)", "- [x] fixed the bug")
    (repo / ss.HANDSHAKE_REL).write_text(text, encoding="utf-8")
    assert any("without evidence" in w for w in ss.verify(repo)["warnings"])


def test_changed_files_must_exist_unless_deleted(repo: Path) -> None:
    ss.stamp(repo)
    state = ss.load_state(repo)
    assert state is not None
    ss.write_state(repo, {**state, "changed_files": [{"path": "gone.py", "status": "M"}]})
    assert any("does not exist" in e for e in ss.verify(repo)["errors"])
    ss.write_state(repo, {**state, "changed_files": [{"path": "gone.py", "status": "D"}]})
    assert not any("does not exist" in e for e in ss.verify(repo)["errors"])


def test_update_gate_requires_state_when_code_changes(repo: Path) -> None:
    ss.stamp(repo)
    _commit_all(repo, "handoff")
    base = _git(repo, "rev-parse", "HEAD")
    (repo / "app.py").write_text("x = 2\n", encoding="utf-8")
    _commit_all(repo, "code without handoff")
    assert any("was not updated" in e for e in ss.verify(repo, require_update_since=base)["errors"])
    ss.stamp(repo, next_action="`pytest`: green")
    _commit_all(repo, "handoff after code")
    assert not any("was not updated" in e for e in ss.verify(repo, require_update_since=base)["errors"])


def test_docs_only_change_needs_no_handoff(repo: Path) -> None:
    base = _git(repo, "rev-parse", "HEAD")
    (repo / "NOTES.md").write_text("notes\n", encoding="utf-8")
    _commit_all(repo, "docs")
    assert ss.update_gate_errors(repo, base) == []


def test_stamp_keeps_human_fields_and_lists_changes(repo: Path) -> None:
    ss.stamp(repo, next_action="`make test`: green", blockers=["need API key"], status="blocked")
    (repo / "app.py").write_text("x = 3\n", encoding="utf-8")
    (repo / "new.py").write_text("z = 1\n", encoding="utf-8")
    state = ss.stamp(repo)
    assert state["next_action"] == "`make test`: green" and state["blockers"] == ["need API key"]
    assert {"path": "app.py", "status": "M"} in state["changed_files"]
    assert {"path": "new.py", "status": "A"} in state["changed_files"]
    assert all(f["path"] != ss.STATE_REL for f in state["changed_files"])
    assert not list((repo / "agent_context").glob(".state.*.tmp"))


def _cli(monkeypatch: pytest.MonkeyPatch, repo: Path, *args: str) -> int:
    monkeypatch.setattr("sys.argv", ["memory_os", "--root", str(repo), *args])
    return mos_cli.main()


def test_cli_verify_exit_codes_and_json(repo: Path, capsys: pytest.CaptureFixture[str],
                                        monkeypatch: pytest.MonkeyPatch) -> None:
    assert _cli(monkeypatch, repo, "session", "verify", "--format", "json") == 1
    assert json.loads(capsys.readouterr().out)["ok"] is False
    assert _cli(monkeypatch, repo, "session", "verify", "--warn-only") == 0
    assert _cli(monkeypatch, repo, "session", "stamp", "--status", "in_progress",
                "--next-action", "`pytest`: green", "--verification", "pytest=12 passed") == 0
    capsys.readouterr()
    assert _cli(monkeypatch, repo, "session", "start") == 0
    assert "Agent startup protocol" in capsys.readouterr().out


def test_project_in_a_subdirectory_uses_project_relative_paths(repo: Path) -> None:
    proj = repo / "sub"
    (proj / "agent_context").mkdir(parents=True)
    (proj / ss.HANDSHAKE_REL).write_text(_handshake(), encoding="utf-8")
    (proj / "README.md").write_text("# sub\n", encoding="utf-8")
    (repo / "outside.py").write_text("o = 1\n", encoding="utf-8")
    state = ss.stamp(proj)
    paths = {f["path"] for f in state["changed_files"]}
    assert "README.md" in paths and "outside.py" not in paths
    assert ss.verify(proj)["ok"]


def test_detached_head_keeps_recorded_branch(repo: Path) -> None:
    ss.stamp(repo)
    _commit_all(repo, "handoff")
    _git(repo, "checkout", "-q", "--detach")
    state = ss.stamp(repo)
    assert state["branch"] == "main"
    assert ss.verify(repo)["ok"]

import json
import subprocess
import tomllib
from pathlib import Path

import pytest

from memory_os import MemoryOSConfig
from memory_os.cli import build_parser
from memory_os.modules.validator import MemoryValidator
from memory_os.standards import Standards, load_standards, parse_standards
from memory_os.toolkit.standards_installer import (
    BLOCK_END,
    BLOCK_START,
    DOC_RELPATH,
    POLICY_ID,
    StandardsInstaller,
)

REPO_ROOT = Path(__file__).resolve().parents[1]

# Content change needs a version bump: installed projects detect upgrades by version.
RELEASED = {1: "95b7b040f48c7cbc"}


def _bumped(standards: Standards) -> Standards:
    return Standards(standards.version + 1, standards.title, standards.body + "\n- [ ] New item.\n", standards.sections)


@pytest.fixture
def config(tmp_path: Path) -> MemoryOSConfig:
    root = tmp_path / "project"
    (root / "memory").mkdir(parents=True)
    for name in ("nodes.jsonl", "edges.jsonl"):
        (root / "memory" / name).touch()
    return MemoryOSConfig(str(root / "memory_os.config.json"))


def _tree(root: Path) -> dict[str, bytes]:
    return {
        str(p.relative_to(root)): p.read_bytes()
        for p in root.rglob("*")
        if p.is_file() and p.suffix in {".md", ".jsonl"}
    }


def _states(installer: StandardsInstaller) -> dict[str, str]:
    return {item.component: item.state for item in installer.status()}


def test_checklist_structure_and_version_lock() -> None:
    standards = load_standards()
    assert [s.number for s in standards.sections] == list(range(1, 24))
    assert all(s.items for s in standards.sections)
    assert standards.body.count("- [ ]") == sum(len(s.items) for s in standards.sections)
    assert RELEASED[standards.version] == standards.sha256


def test_parse_rejects_missing_frontmatter() -> None:
    with pytest.raises(ValueError):
        parse_standards("## 1. X\n- [ ] y\n")


def test_install_is_complete_valid_and_idempotent(config: MemoryOSConfig) -> None:
    installer = StandardsInstaller(config)
    assert set(_states(installer).values()) == {"missing"}
    ok, _ = installer.install()
    assert ok
    assert all(item.ok for item in installer.status())

    nodes = [json.loads(line) for line in (config.memory_dir / "nodes.jsonl").read_text(encoding="utf-8").splitlines()]
    assert sum(n["type"] == "policy" for n in nodes) == 1
    assert 2 <= sum(n["type"] == "rule" for n in nodes) <= 5
    validator = MemoryValidator(config)
    assert validator.validate_nodes() == []
    assert validator.validate_edges() == []

    before = _tree(config.root_dir)
    assert installer.install() == (True, ["standards v1 already current"])
    assert _tree(config.root_dir) == before


def test_dry_run_writes_nothing(config: MemoryOSConfig) -> None:
    before = _tree(config.root_dir)
    ok, actions = StandardsInstaller(config).install(dry_run=True)
    assert ok and actions
    assert _tree(config.root_dir) == before


def test_upgrade_keeps_project_rules_and_node_ids(config: MemoryOSConfig) -> None:
    agents = config.root_dir / "AGENTS.md"
    agents.write_text("# Project\n\nOwn rule.\n", encoding="utf-8")
    StandardsInstaller(config).install()
    agents.write_text(agents.read_text(encoding="utf-8") + "\nOverride: 22.7 not applicable.\n", encoding="utf-8")

    newer = StandardsInstaller(config, _bumped(load_standards()))
    assert _states(newer)[DOC_RELPATH] == "outdated"
    assert newer.install()[0]
    assert all(item.ok for item in newer.status())
    text = agents.read_text(encoding="utf-8")
    assert text.count(BLOCK_START) == text.count(BLOCK_END) == 1
    assert "Own rule." in text and "Override: 22.7" in text
    ids = [json.loads(line)["id"] for line in (config.memory_dir / "nodes.jsonl").read_text(encoding="utf-8").splitlines()]
    assert len(ids) == len(set(ids)) == 6


def test_older_package_does_not_downgrade_project(config: MemoryOSConfig) -> None:
    StandardsInstaller(config, _bumped(load_standards())).install()
    before = _tree(config.root_dir)
    old = StandardsInstaller(config)
    assert all(item.ok for item in old.status())
    ok, actions = old.install()
    assert ok and "newer" in actions[0]
    assert _tree(config.root_dir) == before


def test_hand_edited_copy_is_not_overwritten_without_force(config: MemoryOSConfig) -> None:
    installer = StandardsInstaller(config)
    installer.install()
    doc = config.root_dir / DOC_RELPATH
    doc.write_text(doc.read_text(encoding="utf-8") + "\nlocal note\n", encoding="utf-8")
    ok, _ = installer.install()
    assert not ok and "local note" in doc.read_text(encoding="utf-8")
    assert installer.install(force=True)[0]
    assert "local note" not in doc.read_text(encoding="utf-8")


def test_superseded_node_is_respected(config: MemoryOSConfig) -> None:
    installer = StandardsInstaller(config)
    installer.install()
    installer.repository.update_node("rule:standards-unix", {"status": "superseded", "summary": "Project decision"})
    assert _states(installer)["rule:standards-unix"] == "overridden"
    assert installer.install() == (True, ["standards v1 already current"])


@pytest.mark.parametrize(("content", "expected"), [("# Own\n", True), ("@AGENTS.md\n", False)])
def test_claude_md_gets_block_unless_it_imports_agents(config: MemoryOSConfig, content: str, expected: bool) -> None:
    claude = config.root_dir / "CLAUDE.md"
    claude.write_text(content, encoding="utf-8")
    StandardsInstaller(config).install()
    assert (BLOCK_START in claude.read_text(encoding="utf-8")) is expected


def _run(root: Path, *argv: str) -> int:
    args = build_parser().parse_args(["--root", str(root), *argv])
    return args.func(args, MemoryOSConfig(str(root / "memory_os.config.json")))


def test_cli_init_then_integrate_then_status(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert _run(tmp_path, "init") == 0
    assert (tmp_path / DOC_RELPATH).is_file()
    assert POLICY_ID in (tmp_path / "memory" / "nodes.jsonl").read_text(encoding="utf-8")
    assert not (tmp_path / "AGENTS.md").exists()
    capsys.readouterr()

    assert _run(tmp_path, "standards", "status", "--format", "json") == 1
    captured = capsys.readouterr()
    assert json.loads(captured.out)["ok"] is False
    assert "standards install" in captured.err

    assert _run(tmp_path, "integrate") == 0
    assert _run(tmp_path, "standards", "status") == 0


def test_cli_show_section(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert _run(tmp_path, "standards", "show", "--section", "21", "--format", "json") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["sections"][0]["items"][0]["id"] == "21.1"
    assert _run(tmp_path, "standards", "show", "--section", "99") == 1
    assert "99" in capsys.readouterr().err


def test_every_tracked_data_file_ships_in_the_wheel() -> None:
    package = REPO_ROOT / "src" / "memory_os"
    globs = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["setuptools"]["package-data"]["memory_os"]
    shipped = {p.relative_to(package).as_posix() for g in globs for p in package.glob(g)}
    tracked = subprocess.run(
        ["git", "ls-files", "--", "src/memory_os"], cwd=REPO_ROOT, capture_output=True, encoding="utf-8", check=True
    ).stdout.splitlines()
    data = {f.removeprefix("src/memory_os/") for f in tracked if not f.endswith(".py")}
    # Developer docs and the empty internal graph are not read from an installed package.
    unshipped = {f for f in data - shipped if not f.startswith(("docs/", "memory_graph/")) and f != "ui/integration.md"}
    assert unshipped == set()

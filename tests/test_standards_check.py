import json
import subprocess
from pathlib import Path

import pytest

from memory_os import MemoryOSConfig
from memory_os.cli import build_parser
from memory_os.standards import load_standards
from memory_os.toolkit.ci_gate import CIGateOptions, CIGateRunner
from memory_os.toolkit.standards_check import (
    RULE_ITEMS,
    ChangeSet,
    StandardsCheckError,
    _file_name_findings,
    _python_findings,
    load_disabled_rules,
    run_standards_check,
)

OLD_DEBT = "def load(p):\n    return open(p).read()\n"


class Repo:
    def __init__(self, root: Path):
        self.root = root
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", "Test")
        self.git("config", "user.email", "test@example.com")
        self.git("config", "core.autocrlf", "false")

    def git(self, *args: str) -> str:
        return subprocess.run(
            ["git", *args], cwd=self.root, check=True, capture_output=True, encoding="utf-8"
        ).stdout.strip()

    def write(self, name: str, text: str) -> None:
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))

    def commit(self, message: str = "c") -> str:
        self.git("add", "-A")
        self.git("commit", "-q", "-m", message)
        return self.git("rev-parse", "HEAD")

    def rules(self, **scope) -> list[str]:
        report = run_standards_check(ChangeSet(self.root, **scope))
        return [f"{f['file']}:{f['rule']}" for f in report["findings"]]


@pytest.fixture
def repo(tmp_path: Path) -> Repo:
    root = tmp_path / "project"
    root.mkdir()
    repo = Repo(root)
    repo.write("app.py", OLD_DEBT)
    repo.commit()
    return repo


def test_every_rule_points_to_an_existing_item() -> None:
    items = {f"{s.number}.{i}" for s in load_standards().sections for i in range(1, len(s.items) + 1)}
    assert set(RULE_ITEMS.values()) <= items


@pytest.mark.parametrize(("code", "rule"), [
    ("open(p)", "implicit-encoding"),
    ("open(p, 'w')", "implicit-encoding"),
    ("path.read_text()", "implicit-encoding"),
    ("path.write_text(data)", "implicit-encoding"),
    ("subprocess.run(cmd, text=True)", "implicit-encoding"),
    ("os.kill(pid, 0)", "signal-zero-probe"),
    ("subprocess.run(cmd, shell=True)", "risky-exec"),
    ("open(p, 'rb')", None),
    ("open(p, mode='ab')", None),
    ("open(p, encoding='utf-8')", None),
    ("open(p, **options)", None),
    ("path.read_text('utf-8')", None),
    ("path.write_text(data, encoding='utf-8')", None),
    ("subprocess.run(cmd, capture_output=True)", None),
    ("subprocess.run(cmd, text=True, encoding='utf-8')", None),
    ("os.kill(pid, signal.SIGTERM)", None),
])
def test_python_rules(code: str, rule: str | None) -> None:
    assert [f.rule for f, _ in _python_findings(code + "\n", "app.py")] == ([rule] if rule else [])


def test_old_debt_is_ignored_until_its_line_changes(repo: Repo) -> None:
    repo.write("app.py", OLD_DEBT + "\nLIMIT = 3\n")
    assert repo.rules() == []
    repo.write("app.py", OLD_DEBT.replace("open(p)", "open(p, 'r')"))
    assert repo.rules() == ["app.py:implicit-encoding"]
    assert repo.rules(everything=True) == ["app.py:implicit-encoding"]


def test_multiline_call_is_found_when_only_an_inner_line_changes(repo: Repo) -> None:
    repo.write("run.py", "import subprocess\nsubprocess.run(\n    ['x'],\n    check=True,\n)\n")
    repo.commit()
    repo.write("run.py", "import subprocess\nsubprocess.run(\n    ['x'],\n    text=True,\n)\n")
    assert repo.rules() == ["run.py:implicit-encoding"]


def test_staged_scope_reads_the_index_not_the_working_tree(repo: Repo) -> None:
    repo.write("new.py", "open('x')\n")
    repo.git("add", "new.py")
    repo.write("new.py", "open('x', encoding='utf-8')\n")
    assert repo.rules(staged=True) == ["new.py:implicit-encoding"]
    repo.git("add", "new.py")
    assert repo.rules(staged=True) == []


def test_untracked_file_is_checked_by_default(repo: Repo) -> None:
    repo.write("new.py", "open('x')\n")
    assert repo.rules() == ["new.py:implicit-encoding"]


def test_base_scope_and_unknown_base(repo: Repo) -> None:
    base = repo.git("rev-parse", "HEAD")
    repo.write("new.py", "open('x')\n")
    repo.commit()
    assert repo.rules(base=base) == ["new.py:implicit-encoding"]
    with pytest.raises(StandardsCheckError, match="fetch-depth"):
        ChangeSet(repo.root, base="no-such-ref")


def test_pure_rename_does_not_surface_old_debt(repo: Repo) -> None:
    repo.git("mv", "app.py", "renamed.py")
    assert repo.rules(staged=True) == []


def test_repository_without_commits(tmp_path: Path) -> None:
    root = tmp_path / "fresh"
    root.mkdir()
    fresh = Repo(root)
    fresh.write("a.py", "open('x')\n")
    fresh.git("add", "a.py")
    assert fresh.rules() == ["a.py:implicit-encoding"]
    assert fresh.rules(staged=True) == ["a.py:implicit-encoding"]


def test_project_in_a_subdirectory_of_the_repository(repo: Repo) -> None:
    repo.write("services/api/main.py", "x = 1\n")
    repo.commit()
    repo.write("services/api/main.py", "x = 1\nopen('x')\n")
    repo.write("other.py", "open('x')\n")
    repo.git("add", "-A")
    report = run_standards_check(ChangeSet(repo.root / "services" / "api", staged=True))
    assert [(f["file"], f["line"]) for f in report["findings"]] == [("main.py", 2)]


class _FakeChanges:
    def __init__(self, tracked: list[str], new: list[str]):
        self.tracked, self.files = sorted({*tracked, *new}), new

    def is_new(self, path: str) -> bool:
        return path in self.files


# File systems on macOS and Windows cannot hold these names, so the rule is tested on lists.
@pytest.mark.parametrize(("tracked", "new", "rule"), [
    ([], "docs/a:b.md", "non-portable-file-name"),
    ([], "src/aux.py", "non-portable-file-name"),
    ([], "notes./x.md", "non-portable-file-name"),
    (["README.md"], "readme.md", "case-collision"),
    (["Src/a.py"], "src/b.py", "case-collision"),
    ([], "config/.env", "secret-file"),
    ([], ".env.example", None),
    ([], "src/console.py", None),
    (["src/a.py"], "src/b.py", None),
])
def test_file_name_rules(tracked: list[str], new: str, rule: str | None) -> None:
    found = [f.rule for f in _file_name_findings(_FakeChanges(tracked, [new]))]
    assert found == ([rule] if rule else [])


def test_suppression_needs_the_matching_rule(repo: Repo) -> None:
    repo.write("a.py", "open('x')  # standards: allow implicit-encoding\n")
    repo.write("b.py", "open('x')  # standards: allow risky-exec\n")
    assert repo.rules() == ["b.py:implicit-encoding"]


def test_disabled_rules_need_a_known_rule_and_a_reason(repo: Repo) -> None:
    repo.write("a.py", "open('x')\n")
    disabled = load_disabled_rules({"standards": {"disabled_rules": {"implicit-encoding": "ASCII only"}}})
    report = run_standards_check(ChangeSet(repo.root), disabled)
    assert report["ok"] and report["disabled_rules"] == {"implicit-encoding": "ASCII only"}
    assert load_disabled_rules({}) == {}
    for bad in ({"no-such-rule": "x"}, {"risky-exec": " "}, ["risky-exec"]):
        with pytest.raises(StandardsCheckError):
            load_disabled_rules({"standards": {"disabled_rules": bad}})


def _run(root: Path, *argv: str) -> int:
    args = build_parser().parse_args(["--root", str(root), "standards", "check", *argv])
    return args.func(args, MemoryOSConfig(str(root / "memory_os.config.json")))


def test_cli_exit_codes_and_streams(repo: Repo, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert _run(repo.root) == 0
    repo.write("a.py", "open('x')\n")
    capsys.readouterr()
    assert _run(repo.root, "--format", "json") == 1
    captured = capsys.readouterr()
    assert json.loads(captured.out)["findings"][0]["item"] == "23.5"
    assert "1 error(s)" in captured.err

    outside = tmp_path / "not-a-repo"
    outside.mkdir()
    assert _run(outside) == 2
    captured = capsys.readouterr()
    assert captured.out == "" and "Error" in captured.err


def test_ci_gate_blocks_on_new_violations_only_when_base_is_given(repo: Repo) -> None:
    base = repo.git("rev-parse", "HEAD")
    repo.write("new.py", "open('x')\n")
    repo.commit()
    runner = CIGateRunner(MemoryOSConfig(str(repo.root / "memory_os.config.json")))

    def standards_checks(**options) -> list[dict]:
        report = runner.run(CIGateOptions(require_evidence=False, **options))
        return [c for c in report["checks"] if c["name"] == "standards-check"]

    assert standards_checks() == []
    failed = standards_checks(standards_base=base)[0]
    assert not failed["ok"] and failed["blocking"] and "new.py:1" in failed["detail"]
    assert "fetch-depth" in standards_checks(standards_base="missing")[0]["detail"]

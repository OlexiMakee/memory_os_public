import os
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = REPO_ROOT / "src"

# Caches produced by the interpreter/pytest itself, not by code under test.
_SNAPSHOT_IGNORED_DIRS = {".git", "__pycache__", ".pytest_cache", ".venv", ".venv-train", ".mypy_cache", ".ruff_cache"}

_ISOLATED_ENV_VARS = ("MEMORY_OS_CONFIG_PATH", "MEMORY_OS_LOG_DIR", "MEMORY_OS_INTERNAL_MEMORY_DIR")


def _snapshot_repo_tree() -> set[str]:
    paths: set[str] = set()
    for dirpath, dirnames, filenames in os.walk(REPO_ROOT):
        dirnames[:] = [d for d in dirnames if d not in _SNAPSHOT_IGNORED_DIRS and not d.endswith(".egg-info")]
        rel_dir = Path(dirpath).relative_to(REPO_ROOT)
        for name in dirnames + filenames:
            paths.add(str(rel_dir / name))
    return paths


@pytest.fixture(autouse=True)
def isolated_workdir(tmp_path, monkeypatch):
    """Run every test from an empty tmp dir.

    MemoryOSConfig resolves its root from cwd and internal_memory_dir defaults to the
    installed package, so without this tests scaffold agent_context/, memory/, specs/,
    memory_os.config.json in the repo root and drop .lock files into src/.
    """
    workdir = tmp_path / "workdir"
    workdir.mkdir()
    monkeypatch.chdir(workdir)
    for var in _ISOLATED_ENV_VARS:
        monkeypatch.delenv(var, raising=False)
    # Subprocess CLI tests inherit cwd=workdir, so a relative PYTHONPATH=src would break.
    pythonpath = os.environ.get("PYTHONPATH", "")
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join(p for p in (str(SRC_DIR), pythonpath) if p))
    # Env var (not a monkeypatched property) so CLI subprocesses inherit it too.
    monkeypatch.setenv("MEMORY_OS_INTERNAL_MEMORY_DIR", str(tmp_path / "internal_memory"))
    return workdir


def pytest_sessionstart(session):
    session.config._repo_tree_before = _snapshot_repo_tree()


def pytest_sessionfinish(session, exitstatus):
    before = getattr(session.config, "_repo_tree_before", None)
    if before is None:
        return
    leaked = sorted(_snapshot_repo_tree() - before)
    if not leaked:
        return
    reporter = session.config.pluginmanager.get_plugin("terminalreporter")
    lines = ["Tests leaked files into the repository tree (use tmp_path):"] + [f"  {p}" for p in leaked]
    if reporter is not None:
        reporter.write_sep("=", "repo root hygiene check failed", red=True)
        for line in lines:
            reporter.write_line(line)
    session.exitstatus = pytest.ExitCode.TESTS_FAILED

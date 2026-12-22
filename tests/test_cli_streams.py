"""stdout carries data, stderr carries messages, the exit code carries the outcome."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from memory_os.cli import build_parser, main


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]):
    def run(*argv: str) -> tuple[int, str, str]:
        monkeypatch.setattr(sys, "argv", ["memory_os", "--root", str(tmp_path), *argv])
        # main() sets this for the whole process; monkeypatch restores it after the test.
        monkeypatch.setenv("MEMORY_OS_CONFIG_PATH", "")
        code = main()
        captured = capsys.readouterr()
        return code, captured.out, captured.err

    code, out, _ = run("init", "--json")
    assert code == 0 and json.loads(out)["ok"]
    return run


@pytest.mark.parametrize("argv", [
    ["integrate"],
    ["validate"],
    ["sync"],
    ["review"],
    ["transition"],
    ["comm", "rotate"],
    ["standards", "install"],
    ["memory", "write", "--type", "fact", "--summary", "plain fact"],
])
def test_json_flag_prints_exactly_one_document(project, argv: list[str]) -> None:
    code, out, _ = project(*argv, "--json")
    assert code == 0
    json.loads(out)


def test_task_transitions_return_the_task(project) -> None:
    task_id = json.loads(project("task", "create", "--title", "demo", "--json")[1])["id"]
    steps = [
        (["claim", task_id, "--agent", "codex"], "claimed"),
        (["start", task_id], "running"),
        (["done", task_id], "done"),
    ]
    for argv, status in steps:
        code, out, _ = project("task", *argv, "--json")
        assert code == 0 and json.loads(out)["status"] == status
    out = project("handoff", "build", "--task-id", task_id, "--json")[1]
    assert Path(json.loads(out)["path"]).is_file()


def test_written_node_can_be_approved_by_the_returned_id(project) -> None:
    out = project("memory", "write", "--type", "fact", "--summary", "plain fact", "--json")[1]
    node_id = json.loads(out)["node_id"]
    assert [n["id"] for n in json.loads(project("review", "--json")[1])] == [node_id]
    assert json.loads(project("approve", node_id, "--json")[1])["status"] == "verified"


@pytest.mark.parametrize("argv", [
    ["approve", "no-such-node"],
    ["memory", "show", "no-such-node"],
    ["undo", "--task-id", "no-such-task"],
])
def test_failure_goes_to_stderr_only(project, argv: list[str]) -> None:
    code, out, err = project(*argv)
    assert code == 1
    assert out == ""
    assert "no-such" in err


def test_ctrl_c_exits_without_a_traceback(project, monkeypatch: pytest.MonkeyPatch) -> None:
    def interrupted(args, config):
        raise KeyboardInterrupt

    parser = build_parser()
    monkeypatch.setattr("memory_os.cli.build_parser", lambda: parser)
    monkeypatch.setattr(parser, "parse_args", lambda: _namespace(interrupted))
    code, _, err = project("validate")
    assert code == 130 and err.strip() == "Interrupted"


def _namespace(func):
    import argparse

    return argparse.Namespace(config=None, root=None, space="default", func=func)


@pytest.mark.skipif(os.name == "nt", reason="Windows reports a closed pipe as a different OSError")
def test_closed_pipe_is_silent() -> None:
    read_end, write_end = os.pipe()
    os.close(read_end)
    try:
        result = subprocess.run(
            [sys.executable, "-m", "memory_os", "standards", "show"],
            stdout=write_end, stderr=subprocess.PIPE, encoding="utf-8", check=False, timeout=60,
        )
    finally:
        os.close(write_end)
    assert result.returncode == 141
    assert result.stderr == ""


def test_context_build_writes_the_pack(project, tmp_path: Path) -> None:
    code, _, _ = project("context", "build", "--task", "Fix Export")
    assert code == 0
    assert (tmp_path / "agent_context" / "context_packs" / "fix-export" / "pack.json").is_file()

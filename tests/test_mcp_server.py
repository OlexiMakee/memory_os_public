"""The command that mcp-install writes must start a working stdio MCP server."""

from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import tomllib
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest

SUMMARY = "Ключі сховища оновлюємо щомісяця"


def cli(*argv: str, cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "memory_os", *argv],
        cwd=cwd, capture_output=True, encoding="utf-8", check=True, timeout=60,
    )


def request(msg_id: int, method: str, **params: Any) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": msg_id, "method": method, "params": params}


def talk(command: list[str], messages: list[dict[str, Any]], cwd: Path) -> tuple[dict[int, dict[str, Any]], str]:
    """Send messages, close stdin, and require every stdout line to be a protocol message."""
    done = subprocess.run(
        command, cwd=cwd, capture_output=True, encoding="utf-8", timeout=60,
        # Raw UTF-8, as real clients send it: ASCII escapes would hide a wrong stdin encoding.
        input="".join(json.dumps(m, ensure_ascii=False) + "\n" for m in messages),
    )
    assert done.returncode == 0, done.stderr
    replies = [json.loads(line) for line in done.stdout.splitlines()]
    assert all(r["jsonrpc"] == "2.0" for r in replies)
    return {r["id"]: r["result"] for r in replies}, done.stderr


def tool_result(reply: dict[str, Any]) -> dict[str, Any]:
    assert reply["isError"] is False, reply
    return json.loads(reply["content"][0]["text"])


def installed_command(client: str, project: Path) -> list[str]:
    if client == "codex":
        text = (project / ".codex" / "config.toml").read_text(encoding="utf-8")
        entry = tomllib.loads(text)["mcp_servers"]["memory_os"]
    else:
        path = project / (".mcp.json" if client == "claude" else ".cursor/mcp.json")
        entry = json.loads(path.read_text(encoding="utf-8"))["mcpServers"]["memory-os"]
    return [entry["command"], *entry["args"]]


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "project"
    root.mkdir()
    cli("init", cwd=root)
    cli("memory", "write", "--id", "fact:vault", "--type", "fact", "--summary", SUMMARY, cwd=root)
    return root


@pytest.mark.parametrize("client", ["claude", "cursor", "codex"])
def test_installed_command_serves_the_project_from_any_folder(client: str, project: Path, tmp_path: Path) -> None:
    cli("mcp-install", "--client", client, cwd=project)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()

    replies, stderr = talk(installed_command(client, project), [
        request(1, "initialize", protocolVersion="2024-11-05", capabilities={}, clientInfo={"name": "t", "version": "0"}),
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        request(2, "tools/list"),
        request(3, "tools/call", name="run_doctor", arguments={}),
        request(4, "tools/call", name="search_memory", arguments={"query": "сховища"}),
    ], cwd=elsewhere)

    assert replies[1]["capabilities"] == {"tools": {}}
    assert "search_memory" in {t["name"] for t in replies[2]["tools"]}
    assert Path(tool_result(replies[3])["root"]) == project.resolve()
    assert tool_result(replies[4])["results"][0]["id"] == "fact:vault"
    assert list(elsewhere.iterdir()) == []
    assert '"messages_processed": 5' in stderr


def test_server_honours_config_and_space(project: Path, tmp_path: Path) -> None:
    custom = project / "custom.json"
    custom.write_text(json.dumps({"memory_dir": "other", "db_path": "other/memory_os.db"}), encoding="utf-8")
    options = ["--config", str(custom), "--space", "team"]
    cli(*options, "memory", "write", "--id", "fact:team", "--type", "fact", "--summary", SUMMARY, cwd=tmp_path)
    with closing(sqlite3.connect(project / "other" / "team" / "memory_os.db")) as db:
        assert db.execute("SELECT count(*) FROM graph_nodes WHERE id = 'fact:team'").fetchone() == (1,)

    replies, _ = talk(
        [sys.executable, "-m", "memory_os", *options, "mcp", "serve", "--write"],
        [request(1, "tools/call", name="search_memory", arguments={"query": "сховища"})],
        cwd=tmp_path,
    )
    found = {n["id"] for n in tool_result(replies[1])["results"]}
    assert "fact:team" in found
    assert "fact:vault" not in found


@pytest.mark.parametrize("client", ["claude", "cursor"])
def test_reinstall_repairs_the_old_json_entry_only(client: str, project: Path) -> None:
    path = project / (".mcp.json" if client == "claude" else ".cursor/mcp.json")
    path.parent.mkdir(exist_ok=True)
    other = {"command": "npx", "args": ["other"], "env": {"A": "1"}}
    broken = {"command": sys.executable, "args": ["-m", "memory_os", "--root", str(project), "mcp"]}
    path.write_text(json.dumps({"mcpServers": {"other": other, "memory-os": broken}}), encoding="utf-8")

    cli("mcp-install", "--client", client, cwd=project)

    assert installed_command(client, project)[-3:] == ["mcp", "serve", "--write"]
    assert json.loads(path.read_text(encoding="utf-8"))["mcpServers"]["other"] == other


def test_reinstall_repairs_the_old_codex_entry_only(project: Path) -> None:
    path = project / ".codex" / "config.toml"
    path.parent.mkdir()
    path.write_text(
        '[mcp_servers.memory_os]\ncommand = "python"\nargs = ["-m", "memory_os", "mcp"]\n\n'
        '[mcp_servers.other]\ncommand = "npx"\nargs = ["other"]\n',
        encoding="utf-8",
    )

    cli("mcp-install", "--client", "codex", cwd=project)

    assert installed_command("codex", project)[-3:] == ["mcp", "serve", "--write"]
    servers = tomllib.loads(path.read_text(encoding="utf-8"))["mcp_servers"]
    assert servers["other"] == {"command": "npx", "args": ["other"]}

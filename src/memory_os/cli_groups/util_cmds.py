import argparse
import contextlib
import functools
import io
import json
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from memory_os import MemoryOSConfig
from memory_os.core.storage import FileSystemMemoryStorage

Command = Callable[[argparse.Namespace, MemoryOSConfig], int]


def print_json(payload: Any) -> None:
    print(json.dumps(payload, indent=2, ensure_ascii=False))


def json_message(command: Command) -> Command:
    """`--json` for a command whose whole result is a message: the text moves into one JSON document."""
    @functools.wraps(command)
    def wrapper(args: argparse.Namespace, config: MemoryOSConfig) -> int:
        if not getattr(args, "json", False):
            return command(args, config)
        with contextlib.redirect_stdout(io.StringIO()) as text:
            code = command(args, config)
        print_json({"ok": code == 0, "exit_code": code, "message": text.getvalue().strip()})
        return code
    return wrapper


def print_graph_change(config: MemoryOSConfig, run: Callable[[], int], **fields: Any) -> int:
    """Runs a graph command with its progress on stderr and prints what it changed in the graph files."""
    def load() -> tuple[set[str], set[tuple[str, str, str]]]:
        storage = FileSystemMemoryStorage()
        nodes = storage.load_jsonl(config.memory_dir / "nodes.jsonl")
        edges = storage.load_jsonl(config.memory_dir / "edges.jsonl")
        return {n["id"] for n in nodes}, {(e["source"], e["target"], e["type"]) for e in edges}

    def as_edges(keys: set[tuple[str, str, str]]) -> list[dict[str, str]]:
        return [{"source": s, "target": t, "type": kind} for s, t, kind in sorted(keys)]

    nodes_before, edges_before = load()
    with contextlib.redirect_stdout(sys.stderr):
        code = run()
    nodes_after, edges_after = load()
    print_json({
        "ok": code == 0,
        "exit_code": code,
        **fields,
        "nodes_added": sorted(nodes_after - nodes_before),
        "nodes_removed": sorted(nodes_before - nodes_after),
        "edges_added": as_edges(edges_after - edges_before),
        "edges_removed": as_edges(edges_before - edges_after),
    })
    return code


def write_if_missing(path: Path, content: str, actions: list[str]) -> None:
    if path.exists():
        actions.append(f"exists {path}")
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    actions.append(f"created {path}")

def append_if_absent(path: Path, marker: str, content: str, actions: list[str]) -> None:
    if path.exists():
        text = path.read_text(encoding="utf-8", errors="ignore")
        if marker in text:
            actions.append(f"already integrated {path}")
            return
        path.write_text(text.rstrip() + "\n" + content.lstrip(), encoding="utf-8")
        actions.append(f"updated {path}")
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content.lstrip(), encoding="utf-8")
    actions.append(f"created {path}")

def _safe_yaml_dump(payload: dict[str, Any]) -> str:
    try:
        import yaml
    except ModuleNotFoundError:
        return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    return yaml.safe_dump(payload, allow_unicode=True, default_flow_style=False, sort_keys=False)

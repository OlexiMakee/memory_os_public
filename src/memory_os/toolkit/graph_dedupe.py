"""Collapse duplicate node ids / edge keys, e.g. left behind by merge=union git merges."""

from __future__ import annotations

from typing import Any

from memory_os.core.repository import MemoryRepository


def _pick_node(rows: list[dict[str, Any]]) -> dict[str, Any]:
    # Latest freshness wins; on a tie the later line wins (the most recent append).
    best_idx = max(range(len(rows)), key=lambda i: (str(rows[i].get("freshness", "")), i))
    return rows[best_idx]


def _collapse(rows: list[dict[str, Any]], keyfn, pick) -> tuple[list[dict[str, Any]], int]:
    groups: dict[Any, list[dict[str, Any]]] = {}
    order: list[Any] = []
    for row in rows:
        key = keyfn(row)
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append(row)
    collapsed = [pick(groups[key]) for key in order]
    return collapsed, len(rows) - len(collapsed)


def dedupe_graph(repo: MemoryRepository, dry_run: bool = False) -> dict[str, Any]:
    storage = repo.storage
    nodes = storage.load_jsonl(repo._get_nodes_path())
    edges = storage.load_jsonl(repo._get_edges_path())
    new_nodes, removed_nodes = _collapse(nodes, lambda r: r.get("id"), _pick_node)
    new_edges, removed_edges = _collapse(
        edges, lambda r: (r.get("source"), r.get("target"), r.get("type")), lambda rows: rows[-1]
    )
    result = {"dry_run": dry_run, "duplicate_nodes_removed": removed_nodes, "duplicate_edges_removed": removed_edges}
    if dry_run:
        return result
    event = {
        "event": "memory.graph.deduped",
        "node_id": "memory/nodes.jsonl",
        "claim": f"Collapsed {removed_nodes} duplicate node row(s) and {removed_edges} duplicate edge row(s)",
        "validator": "graph_dedupe",
        "status": "accepted",
    }
    if removed_nodes:
        repo.replace_nodes(new_nodes, events=[event])
    if removed_edges:
        repo.replace_edges(new_edges, events=[] if removed_nodes else [event])
    return result

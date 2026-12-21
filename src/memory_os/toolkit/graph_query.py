"""Stdlib graph query engine for Memory OS (explain, shortest path, report)."""

from __future__ import annotations

from collections import Counter, defaultdict, deque
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from memory_os.core.config import MemoryOSConfig
from memory_os.core.models import MemoryEdge, MemoryNode
from memory_os.core.repository import MemoryRepository
from memory_os.core.storage import FileSystemMemoryStorage
from memory_os.modules.search import MemorySearcher


def _load_graph(config: MemoryOSConfig) -> Tuple[List[MemoryNode], List[MemoryEdge]]:
    repo = MemoryRepository(FileSystemMemoryStorage(), config)
    return repo.get_nodes(), repo.get_edges()


def _resolve_node(nodes: List[MemoryNode], query: str) -> Optional[MemoryNode]:
    """Resolve a query string to the best matching MemoryNode."""
    q = query.strip()
    if not q:
        return None
    q_low = q.lower()

    for node in nodes:
        if node.id == q:
            return node
    for node in nodes:
        if node.id.lower() == q_low:
            return node

    suffix_matches = [
        node for node in nodes
        if node.id.lower().endswith(":" + q_low)
        or node.id.lower().endswith("." + q_low)
        or node.id.lower().endswith("_" + q_low)
    ]
    if suffix_matches:
        suffix_matches.sort(key=lambda n: (len(n.id), n.id))
        return suffix_matches[0]

    id_matches = [node for node in nodes if q_low in node.id.lower()]
    if id_matches:
        id_matches.sort(key=lambda n: (len(n.id), n.id))
        return id_matches[0]

    summary_matches = [node for node in nodes if q_low in node.summary.lower()]
    if summary_matches:
        summary_matches.sort(key=lambda n: (len(n.id), n.id))
        return summary_matches[0]

    return None


def _edge_origin(edge: MemoryEdge) -> str:
    return edge.origin if edge.origin in {"EXTRACTED", "INFERRED", "EXPLICIT"} else "UNSPECIFIED"


def explain_node(config: MemoryOSConfig, query: str) -> Dict[str, Any]:
    """Inspect a node's details, neighbors, degree, and failed_attempt warnings."""
    nodes, edges = _load_graph(config)
    node = _resolve_node(nodes, query)
    if node is None:
        return {
            "found": False,
            "query": query,
            "error": f"Node not found for query: {query}",
        }

    incoming = [
        {
            "source": e.source,
            "relation": e.type,
            "origin": _edge_origin(e),
            "confidence": e.confidence,
            "reason": e.reason,
        }
        for e in edges
        if e.target == node.id
    ]
    outgoing = [
        {
            "target": e.target,
            "relation": e.type,
            "origin": _edge_origin(e),
            "confidence": e.confidence,
            "reason": e.reason,
        }
        for e in edges
        if e.source == node.id
    ]

    searcher = MemorySearcher(config)
    warnings = searcher.find_failed_attempts(
        files=node.evidence,
        query=f"{node.id} {node.summary}",
    )
    warnings = [w for w in warnings if w["id"] != node.id]

    return {
        "found": True,
        "query": query,
        "node": node.to_dict(),
        "in_degree": len(incoming),
        "out_degree": len(outgoing),
        "degree": len(incoming) + len(outgoing),
        "incoming_edges": incoming,
        "outgoing_edges": outgoing,
        "warnings": warnings,
    }


def _build_adjacency(
    edges: List[MemoryEdge],
    directed: bool = False,
) -> Dict[str, List[Tuple[str, str, str, str]]]:
    adj: Dict[str, List[Tuple[str, str, str, str]]] = defaultdict(list)
    for edge in edges:
        origin = _edge_origin(edge)
        adj[edge.source].append((edge.target, edge.type, origin, "out"))
        if not directed:
            adj[edge.target].append((edge.source, edge.type, origin, "in"))
    return adj


def shortest_path(
    config: MemoryOSConfig,
    source_query: str,
    target_query: str,
    max_depth: int = 8,
    directed: bool = False,
) -> Dict[str, Any]:
    """Find shortest BFS path between two nodes up to max_depth hops."""
    nodes, edges = _load_graph(config)
    src = _resolve_node(nodes, source_query)
    if src is None:
        return {
            "found": False,
            "source_query": source_query,
            "target_query": target_query,
            "error": f"Source node not found: {source_query}",
            "path": [],
        }
    tgt = _resolve_node(nodes, target_query)
    if tgt is None:
        return {
            "found": False,
            "source_query": source_query,
            "target_query": target_query,
            "error": f"Target node not found: {target_query}",
            "path": [],
        }

    if src.id == tgt.id:
        return {
            "found": True,
            "source": src.id,
            "target": tgt.id,
            "hops": 0,
            "directed": directed,
            "path": [],
        }

    adj = _build_adjacency(edges, directed=directed)
    queue: deque[Tuple[str, int]] = deque([(src.id, 0)])
    parent: Dict[str, Tuple[str, str, str, str]] = {}
    visited = {src.id}

    while queue:
        curr, depth = queue.popleft()
        if depth >= max_depth:
            continue
        for nxt, rel, origin, direction in adj.get(curr, []):
            if nxt in visited:
                continue
            visited.add(nxt)
            parent[nxt] = (curr, rel, origin, direction)
            if nxt == tgt.id:
                hops: List[Dict[str, str]] = []
                cursor = tgt.id
                while cursor in parent:
                    prev, r, orig, dirn = parent[cursor]
                    hops.append({
                        "from": prev,
                        "to": cursor,
                        "relation": r,
                        "origin": orig,
                        "direction": dirn,
                    })
                    cursor = prev
                hops.reverse()
                return {
                    "found": True,
                    "source": src.id,
                    "target": tgt.id,
                    "hops": len(hops),
                    "directed": directed,
                    "path": hops,
                }
            queue.append((nxt, depth + 1))

    return {
        "found": False,
        "source": src.id,
        "target": tgt.id,
        "hops": 0,
        "directed": directed,
        "error": f"No path found within {max_depth} hops",
        "path": [],
    }


def graph_report(config: MemoryOSConfig, top_n: int = 10) -> Dict[str, Any]:
    """Compute structural summary of the memory graph (god nodes, origins, clusters)."""
    nodes, edges = _load_graph(config)
    in_deg: Counter[str] = Counter()
    out_deg: Counter[str] = Counter()
    origins: Counter[str] = Counter({"EXTRACTED": 0, "INFERRED": 0, "UNSPECIFIED": 0})

    for edge in edges:
        out_deg[edge.source] += 1
        in_deg[edge.target] += 1
        origins[_edge_origin(edge)] += 1

    node_rows: List[Dict[str, Any]] = []
    clusters: Counter[str] = Counter()
    isolated = 0

    for node in nodes:
        ind = in_deg[node.id]
        outd = out_deg[node.id]
        deg = ind + outd
        if deg == 0:
            isolated += 1
        node_rows.append({
            "id": node.id,
            "type": node.type,
            "summary": node.summary,
            "in_degree": ind,
            "out_degree": outd,
            "degree": deg,
        })
        prefix = "unscoped"
        if node.evidence:
            first = str(node.evidence[0]).replace("\\", "/").lstrip("./")
            parts = Path(first).parts
            prefix = parts[0] if len(parts) > 1 else ("root" if parts else "unscoped")
        clusters[prefix] += 1

    node_rows.sort(key=lambda item: (-item["degree"], -item["in_degree"], item["id"]))
    god_nodes = [row for row in node_rows[: max(top_n, 0)] if row["degree"] > 0]

    return {
        "total_nodes": len(nodes),
        "total_edges": len(edges),
        "edge_origins": dict(origins),
        "god_nodes": god_nodes,
        "isolated_nodes_count": isolated,
        "directory_clusters": dict(sorted(clusters.items(), key=lambda kv: (-kv[1], kv[0]))),
    }

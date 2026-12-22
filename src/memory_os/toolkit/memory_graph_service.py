from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta, UTC
from typing import Any

from memory_os.core.config import MemoryOSConfig
from memory_os.core.patch import RelationPatch, RelationPatchStore
from memory_os.core.repository import MemoryRepository
from memory_os.core.storage import FileSystemMemoryStorage
from memory_os.core.config import now_local_iso, parse_timecode, user_timezone
from memory_os.modules.search import MemorySearcher

INACTIVE_NODE_STATUSES = {"archived", "stale", "superseded"}


class MemoryGraphService:
    def __init__(
        self,
        config: MemoryOSConfig | None = None,
        repository: MemoryRepository | None = None,
        searcher: MemorySearcher | None = None,
    ):
        self.config = config or MemoryOSConfig()
        self.storage = FileSystemMemoryStorage()
        self.repository = repository or MemoryRepository(self.storage, self.config)
        self.searcher = searcher or MemorySearcher(self.config, repository=self.repository)

    @staticmethod
    def _as_list(value: Any) -> list[str]:
        if value is None:
            return []
        if isinstance(value, list):
            return [str(item) for item in value if str(item).strip()]
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        return [str(value)]

    @staticmethod
    def _bounded_int(value: Any, default: int, floor: int = 0, ceiling: int = 500) -> int:
        try:
            parsed = int(value)
        except (TypeError, ValueError):
            return default
        return max(floor, min(ceiling, parsed))

    def _apply_graph_patch(self, patch: RelationPatch, events: list[dict[str, Any]] | None = None) -> tuple[bool, str]:
        store = RelationPatchStore(self.repository)
        patch_id = store.propose(patch)
        return store.apply(patch_id, events=events), patch_id

    def _apply_graph_patches(self, patches: list[RelationPatch], events: list[dict[str, Any]] | None = None) -> tuple[bool, list[str]]:
        store = RelationPatchStore(self.repository)
        patch_ids = [store.propose(patch) for patch in patches]
        return store.apply_many(patch_ids, events=events), patch_ids

    def _load_local_nodes(self) -> list[dict[str, Any]]:
        return self.storage.load_jsonl(self.config.memory_dir / "nodes.jsonl")

    def _load_local_edges(self) -> list[dict[str, Any]]:
        return self.storage.load_jsonl(self.config.memory_dir / "edges.jsonl")

    def _find_local_node(self, node_id: str) -> dict[str, Any] | None:
        for node in self._load_local_nodes():
            if str(node.get("id", "")) == node_id:
                return node
        return None

    def _event(self, name: str, node_id: str, claim: str, evidence: list[str] | None = None, **extra: Any) -> dict[str, Any]:
        event = {
            "timestamp": now_local_iso(self.config),
            "event": name,
            "node_id": node_id,
            "claim": claim,
            "evidence": evidence or [],
            "validator": "memory_graph_service",
            "status": "accepted",
        }
        event.update(extra)
        return event

    def export_graph(self) -> dict[str, Any]:
        return {
            "status": "ok",
            "nodes": self._load_local_nodes(),
            "edges": self._load_local_edges(),
        }

    def timeline(self, days: int = 30, node_type: str = "", status: str = "") -> dict[str, Any]:
        nodes = self._load_local_nodes()
        tz = user_timezone(self.config)
        now = datetime.now(tz).replace(microsecond=0)
        days = self._bounded_int(days, 30, floor=1, ceiling=3660)
        cutoff = now - timedelta(days=days)
        grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)

        for node in nodes:
            if node.get("status") in INACTIVE_NODE_STATUSES:
                continue
            if node_type and str(node.get("type", "")) != node_type:
                continue
            if status and str(node.get("status", "")) != status:
                continue

            ts = None
            for key in ("updated_at", "created_at", "freshness", "valid_from", "last_accessed"):
                parsed = parse_timecode(node.get(key), assume_tz=UTC)
                if parsed is not None:
                    ts = parsed.astimezone(tz).replace(microsecond=0)
                    break
            if ts is None or ts < cutoff:
                continue

            grouped[ts.date().isoformat()].append({
                "id": str(node.get("id", "")),
                "type": str(node.get("type", "")),
                "status": str(node.get("status", "")),
                "summary": str(node.get("summary", "")),
                "tags": self._as_list(node.get("tags")),
                "ts": ts.isoformat(timespec="seconds"),
            })

        days_payload = []
        for date_key in sorted(grouped.keys(), reverse=True):
            day_nodes = sorted(grouped[date_key], key=lambda item: item["ts"], reverse=True)
            days_payload.append({"date": date_key, "nodes": day_nodes})
        return {"status": "ok", "days": days_payload}

    def list_nodes(
        self,
        query: str = "",
        node_type: str = "",
        status: str = "",
        trust: str = "",
        tag: str = "",
        since: str = "",
        include_internal: bool = False,
        limit: int | None = 100,
        offset: int = 0,
    ) -> dict[str, Any]:
        nodes = self._load_local_nodes()
        if include_internal:
            nodes.extend(self.storage.load_jsonl(self.config.internal_memory_dir / "nodes.jsonl"))
        query_l = query.strip().lower()
        tag_l = tag.strip().lower()

        def matches(node: dict[str, Any]) -> bool:
            if node_type and str(node.get("type", "")) != node_type:
                return False
            if status and str(node.get("status", "")) != status:
                return False
            if trust and str(node.get("trust", "")) != trust:
                return False
            if tag_l and tag_l not in {str(t).lower() for t in node.get("tags", [])}:
                return False
            if since and str(node.get("freshness", "")) < since:
                return False
            if query_l:
                text = " ".join([
                    str(node.get("id", "")),
                    str(node.get("summary", "")),
                    " ".join(str(t) for t in node.get("tags", [])),
                    " ".join(str(e) for e in node.get("evidence", [])),
                ]).lower()
                return query_l in text
            return True

        filtered = [node for node in nodes if matches(node)]
        offset = self._bounded_int(offset, 0, floor=0, ceiling=max(0, len(filtered)))
        bounded_limit = None if limit is None else self._bounded_int(limit, 100, floor=1, ceiling=500)
        return {
            "status": "ok",
            "total": len(filtered),
            "limit": bounded_limit,
            "offset": offset,
            "nodes": filtered[offset:] if bounded_limit is None else filtered[offset: offset + bounded_limit],
        }

    def get_node(self, node_id: str) -> dict[str, Any]:
        nodes = self._load_local_nodes()
        edges = self._load_local_edges()
        for node in nodes:
            if str(node.get("id", "")) == node_id:
                return {
                    "status": "ok",
                    "node": node,
                    "edges": [
                        edge for edge in edges
                        if edge.get("source") == node_id or edge.get("target") == node_id
                    ],
                }
        return {"status": "not_found", "node": None, "edges": []}

    def upsert_node(self, payload: dict[str, Any]) -> dict[str, Any]:
        raw = dict(payload.get("node") or payload)
        node_id = str(raw.get("id", "")).strip()
        summary = str(raw.get("summary", "")).strip()
        if not node_id:
            raise ValueError("node id is required")
        if not summary:
            raise ValueError("node summary is required")

        now = now_local_iso(self.config)
        raw["id"] = node_id
        raw["summary"] = summary
        raw["type"] = str(raw.get("type") or "fact")
        raw["status"] = str(raw.get("status") or "draft")
        raw["trust"] = str(raw.get("trust") or "unverified")
        raw["freshness"] = str(raw.get("freshness") or now)
        raw["evidence"] = self._as_list(raw.get("evidence"))
        raw["tags"] = self._as_list(raw.get("tags"))
        raw["related_nodes"] = self._as_list(raw.get("related_nodes"))
        raw["confidence"] = float(raw.get("confidence", 1.0) or 1.0)
        raw.setdefault("indexable", True)

        self.repository.upsert_node(raw, events=[{
            "timestamp": now,
            "event": "memory.ui.node.upserted",
            "node_id": node_id,
            "claim": f"UI memory API upserted node {node_id}",
            "evidence": raw.get("evidence", []),
            "validator": "memory_graph_service",
            "status": "accepted",
        }])
        return self.get_node(node_id)

    def update_node(self, node_id: str, summary: str | None = None, tags: Any = None) -> dict[str, Any]:
        node_id = str(node_id or "").strip()
        if not node_id:
            raise ValueError("node id is required")
        if self._find_local_node(node_id) is None:
            return {"status": "not_found", "node_id": node_id, "updated": False}

        updates: dict[str, Any] = {"freshness": now_local_iso(self.config)}
        if summary is not None:
            updates["summary"] = str(summary).strip()
        if tags is not None:
            updates["tags"] = self._as_list(tags)
        if set(updates.keys()) == {"freshness"}:
            raise ValueError("summary or tags are required")

        applied = self.repository.update_node(
            node_id,
            updates,
            events=[self._event(
                "memory.ui.node.updated",
                node_id,
                f"UI memory API updated node {node_id}",
            )],
        )
        if not applied:
            return {"status": "not_found", "node_id": node_id, "updated": False}
        result = self.get_node(node_id)
        result["updated"] = True
        return result

    def verify_node(self, node_id: str) -> dict[str, Any]:
        node_id = str(node_id or "").strip()
        if not node_id:
            raise ValueError("node id is required")
        if self._find_local_node(node_id) is None:
            return {"status": "not_found", "node_id": node_id, "verified": False}

        now = now_local_iso(self.config)
        applied = self.repository.update_node(
            node_id,
            {"trust": "verified", "protocol_level": 99, "freshness": now},
            events=[self._event(
                "memory.ui.node.verified",
                node_id,
                f"UI memory API verified node {node_id}",
            )],
        )
        return {"status": "ok" if applied else "not_found", "node_id": node_id, "verified": bool(applied)}

    def pin_node(self, node_id: str, pinned: bool) -> dict[str, Any]:
        node_id = str(node_id or "").strip()
        if not node_id:
            raise ValueError("node id is required")
        node = self._find_local_node(node_id)
        if node is None:
            return {"status": "not_found", "node_id": node_id, "pinned": False}

        tags = [tag for tag in self._as_list(node.get("tags")) if tag != "pinned"]
        if bool(pinned):
            tags.append("pinned")
        now = now_local_iso(self.config)
        applied = self.repository.update_node(
            node_id,
            {"tags": tags, "freshness": now},
            events=[self._event(
                "memory.ui.node.pinned",
                node_id,
                f"UI memory API set pinned={bool(pinned)} for node {node_id}",
                pinned=bool(pinned),
            )],
        )
        if not applied:
            return {"status": "not_found", "node_id": node_id, "pinned": False}
        result = self.get_node(node_id)
        result["pinned"] = bool(pinned)
        return result

    def archive_node(self, node_id: str, reason: str = "") -> dict[str, Any]:
        if self.get_node(node_id)["status"] != "ok":
            return {"status": "not_found", "node_id": node_id, "archived": False}

        now = now_local_iso(self.config)
        applied = self.repository.update_node(
            node_id,
            {"status": "archived", "valid_until": now, "freshness": now},
            events=[{
                "timestamp": now,
                "event": "memory.ui.node.archived",
                "node_id": node_id,
                "claim": reason or f"UI memory API archived node {node_id}",
                "evidence": [],
                "validator": "memory_graph_service",
                "status": "accepted",
            }],
        )
        return {"status": "ok" if applied else "error", "node_id": node_id, "archived": bool(applied)}

    def delete_node(self, node_id: str) -> dict[str, Any]:
        node_id = str(node_id or "").strip()
        if not node_id:
            raise ValueError("node id is required")

        nodes = self._load_local_nodes()
        edges = self._load_local_edges()
        node = next((n for n in nodes if str(n.get("id", "")) == node_id), None)
        if node is None:
            return {"status": "not_found", "node_id": node_id, "deleted": False, "deleted_edges": 0}

        remaining_nodes = [n for n in nodes if str(n.get("id", "")) != node_id]
        remaining_edges = [
            edge for edge in edges
            if str(edge.get("source", "")) != node_id and str(edge.get("target", "")) != node_id
        ]
        deleted_edges = len(edges) - len(remaining_edges)
        node_patch = self.repository._make_patch(
            operation="replace_nodes",
            target="memory/nodes.jsonl",
            payload={"nodes": remaining_nodes},
            reason=f"UI memory API deleted node {node_id}",
        )
        edge_patch = self.repository._make_patch(
            operation="replace_edges",
            target="memory/edges.jsonl",
            payload={"edges": remaining_edges},
            reason=f"UI memory API deleted incident edges for {node_id}",
        )
        applied, patch_ids = self._apply_graph_patches(
            [node_patch, edge_patch],
            events=[self._event(
                "memory.ui.node.deleted",
                node_id,
                f"UI memory API deleted node {node_id} and {deleted_edges} incident edge(s)",
                evidence=self._as_list(node.get("evidence")),
                deleted_edges=deleted_edges,
            )],
        )
        return {
            "status": "ok" if applied else "error",
            "node_id": node_id,
            "deleted": bool(applied),
            "deleted_edges": deleted_edges if applied else 0,
            "patch_ids": patch_ids,
        }

    def merge_nodes(self, source_id: str, target_id: str) -> dict[str, Any]:
        source_id = str(source_id or "").strip()
        target_id = str(target_id or "").strip()
        if not source_id or not target_id:
            raise ValueError("source and target are required")
        if source_id == target_id:
            raise ValueError("source and target must differ")

        nodes = self._load_local_nodes()
        edges = self._load_local_edges()
        source_node = next((n for n in nodes if str(n.get("id", "")) == source_id), None)
        target_node = next((n for n in nodes if str(n.get("id", "")) == target_id), None)
        if source_node is None or target_node is None:
            return {
                "status": "not_found",
                "merged": False,
                "source": source_id,
                "target": target_id,
            }

        now = now_local_iso(self.config)
        merged_target = dict(target_node)
        merged_target["evidence"] = sorted(set(self._as_list(target_node.get("evidence")) + self._as_list(source_node.get("evidence"))))
        merged_target["tags"] = sorted(set(self._as_list(target_node.get("tags")) + self._as_list(source_node.get("tags"))))
        source_summary = str(source_node.get("summary", "")).strip()
        target_summary = str(target_node.get("summary", "")).strip()
        if source_summary and source_summary not in target_summary:
            merged_target["summary"] = f"{target_summary} | Merged from: {source_summary}" if target_summary else source_summary
        merged_target["freshness"] = now

        new_nodes = []
        for node in nodes:
            node_id = str(node.get("id", ""))
            if node_id == source_id:
                continue
            if node_id == target_id:
                new_nodes.append(merged_target)
            else:
                new_nodes.append(node)

        new_edges = []
        seen = set()
        for edge in edges:
            rewired = dict(edge)
            if str(rewired.get("source", "")) == source_id:
                rewired["source"] = target_id
            if str(rewired.get("target", "")) == source_id:
                rewired["target"] = target_id
            if rewired.get("source") == rewired.get("target"):
                continue
            key = (rewired.get("source"), rewired.get("target"), rewired.get("type"))
            if key in seen:
                continue
            seen.add(key)
            new_edges.append(rewired)

        node_patch = self.repository._make_patch(
            operation="replace_nodes",
            target="memory/nodes.jsonl",
            payload={"nodes": new_nodes},
            reason=f"UI memory API merged node {source_id} into {target_id}",
        )
        edge_patch = self.repository._make_patch(
            operation="replace_edges",
            target="memory/edges.jsonl",
            payload={"edges": new_edges},
            reason=f"UI memory API rewired merge edges {source_id}->{target_id}",
        )
        applied, patch_ids = self._apply_graph_patches(
            [node_patch, edge_patch],
            events=[self._event(
                "memory.ui.node.merged",
                target_id,
                f"UI memory API merged {source_id} into {target_id}",
                evidence=merged_target.get("evidence", []),
                source_id=source_id,
                target_id=target_id,
            )],
        )
        return {
            "status": "ok" if applied else "error",
            "merged": bool(applied),
            "source": source_id,
            "target": target_id,
            "patch_ids": patch_ids,
        }

    def list_edges(
        self,
        source: str = "",
        target: str = "",
        edge_type: str = "",
        limit: int = 100,
        offset: int = 0,
    ) -> dict[str, Any]:
        edges = self._load_local_edges()
        filtered = [
            edge for edge in edges
            if (not source or edge.get("source") == source)
            and (not target or edge.get("target") == target)
            and (not edge_type or edge.get("type") == edge_type)
        ]
        limit = self._bounded_int(limit, 100, floor=1, ceiling=500)
        offset = self._bounded_int(offset, 0, floor=0, ceiling=max(0, len(filtered)))
        return {
            "status": "ok",
            "total": len(filtered),
            "limit": limit,
            "offset": offset,
            "edges": filtered[offset: offset + limit],
        }

    def upsert_edge(self, payload: dict[str, Any]) -> dict[str, Any]:
        raw = dict(payload.get("edge") or payload)
        source = str(raw.get("source", "")).strip()
        target = str(raw.get("target", "")).strip()
        edge_type = str(raw.get("type", "") or "depends_on").strip()
        if not source or not target:
            raise ValueError("edge source and target are required")
        if not edge_type:
            raise ValueError("edge type is required")

        raw["source"] = source
        raw["target"] = target
        raw["type"] = edge_type
        raw["evidence"] = self._as_list(raw.get("evidence"))
        raw["confidence"] = float(raw.get("confidence", 1.0) or 1.0)
        raw.setdefault("reason", "UI memory API upsert")

        now = now_local_iso(self.config)
        self.repository.upsert_edge(raw, events=[{
            "timestamp": now,
            "event": "memory.ui.edge.upserted",
            "node_id": target,
            "claim": f"UI memory API upserted edge {source}->{target}",
            "evidence": raw.get("evidence", []),
            "validator": "memory_graph_service",
            "status": "accepted",
        }])
        return {"status": "ok", "edge": raw}

    def delete_edge(self, source: str, target: str, edge_type: str) -> dict[str, Any]:
        source = str(source or "").strip()
        target = str(target or "").strip()
        edge_type = str(edge_type or "").strip()
        if not source or not target or not edge_type:
            raise ValueError("edge source, target, and type are required")

        created_by_protocol, required_verification_protocol = self.repository._edge_protocols(edge_type, None)
        patch = RelationPatch(
            operation="delete_edge_soft",
            source=source,
            target=target,
            type=edge_type,
            domain="memory_graph",
            confidence=1.0,
            evidence=[],
            reason=f"UI memory API deleted edge {source}->{target}",
            created_by_protocol=created_by_protocol,
            required_verification_protocol=required_verification_protocol,
        )
        now = now_local_iso(self.config)
        store = RelationPatchStore(self.repository)
        patch_id = store.propose(patch)
        applied = store.apply(patch_id, events=[{
            "timestamp": now,
            "event": "memory.ui.edge.deleted",
            "node_id": target,
            "claim": f"UI memory API deleted edge {source}->{target}",
            "evidence": [],
            "validator": "memory_graph_service",
            "status": "accepted",
        }])
        return {"status": "ok" if applied else "not_found", "deleted": bool(applied), "patch_id": patch_id}

    def list_events(self, node_id: str = "", limit: int = 50) -> dict[str, Any]:
        events = self.storage.load_jsonl(self.config.memory_dir / "events.jsonl")
        if node_id:
            events = [event for event in events if str(event.get("node_id", "")) == node_id]
        limit = self._bounded_int(limit, 50, floor=1, ceiling=500)
        return {
            "status": "ok",
            "total": len(events),
            "limit": limit,
            "events": events[-limit:],
        }

    def browse(
        self,
        query: str = "",
        node_id: str | None = None,
        depth: int = 1,
        limit: int = 3,
        neighbors: int = 8,
        edges_limit: int = 12,
    ) -> dict[str, Any]:
        nodes = self.repository.get_nodes()
        edges = self.repository.get_edges()
        nodes_by_id = {node.id: node for node in nodes if getattr(node, "id", None)}

        focus_ids: list[str] = []
        focus_query = query or node_id or ""
        if node_id:
            if node_id in nodes_by_id:
                focus_ids = [node_id]
            else:
                query_hits = [r for r in self.searcher.search_memory(node_id, depth=max(0, depth)) if r.get("type") != "code_file"]
                focus_ids = [str(r.get("id", "")) for r in query_hits if r.get("id")]
        elif focus_query:
            query_hits = [r for r in self.searcher.search_memory(focus_query, depth=max(0, depth)) if r.get("type") != "code_file"]
            focus_ids = [str(r.get("id", "")) for r in query_hits if r.get("id")]

        focus_ids = [nid for nid in focus_ids if nid in nodes_by_id][: max(1, limit)]
        if not focus_ids:
            return {
                "query": focus_query,
                "focus_ids": [],
                "results": [],
                "status": "not_found",
            }

        report = {
            "query": focus_query,
            "focus_ids": focus_ids,
            "results": [],
            "status": "ok",
        }

        for focus_id in focus_ids:
            focus = nodes_by_id[focus_id]
            inbound = [e for e in edges if e.target == focus_id]
            outbound = [e for e in edges if e.source == focus_id]
            related_ids = {str(nid) for nid in getattr(focus, "related_nodes", []) if str(nid)}
            focus_degree = len(inbound) + len(outbound)
            focus_status = str(getattr(focus, "status", "") or "")
            focus_trust = str(getattr(focus, "trust", "") or "")
            focus_reason_parts = []
            if focus_status in {"draft", "observed"}:
                focus_reason_parts.append(f"status={focus_status}")
            if focus_degree >= 2:
                focus_reason_parts.append(f"degree={focus_degree}")
            if inbound:
                focus_reason_parts.append(f"inbound={len(inbound)}")
            if outbound:
                focus_reason_parts.append(f"outbound={len(outbound)}")
            if related_ids:
                focus_reason_parts.append(f"related={len(related_ids)}")
            if focus_trust and focus_trust != "verified":
                focus_reason_parts.append(f"trust={focus_trust}")
            if not focus_reason_parts:
                focus_reason_parts.append("verified leaf or low-degree node")
            neighbor_ids = set().union(
                {e.source for e in inbound if e.source in nodes_by_id},
                {e.target for e in outbound if e.target in nodes_by_id},
                {nid for nid in related_ids if nid in nodes_by_id},
            )
            neighbor_ids.discard(focus_id)
            neighborhood_nodes = [nodes_by_id[nid].to_dict() for nid in sorted(neighbor_ids)[: neighbors]]
            neighborhood_edges = [
                e.to_dict()
                for e in edges
                if e.source in neighbor_ids | {focus_id} and e.target in neighbor_ids | {focus_id}
            ]
            report["results"].append({
                "focus": focus.to_dict(),
                "focus_signal": {
                    "degree": focus_degree,
                    "inbound": len(inbound),
                    "outbound": len(outbound),
                    "related": len(related_ids),
                    "reason": "; ".join(focus_reason_parts),
                },
                "inbound_edges": [e.to_dict() for e in inbound[: edges_limit]],
                "outbound_edges": [e.to_dict() for e in outbound[: edges_limit]],
                "related_node_ids": sorted(related_ids),
                "neighbor_nodes": neighborhood_nodes,
                "neighbor_edges": neighborhood_edges[: edges_limit],
            })

        return report


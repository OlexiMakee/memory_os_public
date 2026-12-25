from __future__ import annotations

from collections.abc import Iterable
from dataclasses import asdict, dataclass
from typing import Any
from memory_os.core.core import UPSERT_GRAPH_NODE
from memory_os.core.interfaces import IMemoryStorage, IMemoryOSConfig
from memory_os.core.models import MemoryNode, MemoryEdge, TaskCapsule
from memory_os.core.registry import RelationContractRegistry
from memory_os.core.config import now_local_iso
from memory_os.core.index_sync import sync_index

def _reinsert_rows(rows: list[dict[str, Any]], saved: list[dict[str, Any]]) -> None:
    # Ascending-index insertion reconstructs the original order because every
    # row sharing the key was removed first.
    for item in sorted(saved, key=lambda r: int(r.get("index", 0))):
        rows.insert(min(int(item.get("index", 0)), len(rows)), dict(item["row"]))


@dataclass(frozen=True)
class DbOnlyRows:
    """Graph rows that the SQLite index has and the JSONL files do not."""

    nodes: list[dict[str, str]]
    edges: list[dict[str, str]]

    @property
    def count(self) -> int:
        return len(self.nodes) + len(self.edges)


class MemoryRepository:
    """Repository pattern abstracting direct file/database operations for Memory OS."""

    def __init__(self, storage: IMemoryStorage, config: IMemoryOSConfig, indexer: Any | None = None):
        self.storage = storage
        self.config = config
        self.indexer = indexer

    def _get_nodes_path(self):
        return self.config.memory_dir / "nodes.jsonl"

    def _get_edges_path(self):
        return self.config.memory_dir / "edges.jsonl"

    def _get_events_path(self):
        return self.config.memory_dir / "events.jsonl"

    def get_version_hash(self) -> str:
        """Returns a fast string representing the current state version to invalidate caches."""
        import os
        nodes_path = self._get_nodes_path()
        mtime = os.path.getmtime(nodes_path) if nodes_path.exists() else 0.0
        return f"v_{mtime}"

    def _get_capsules_path(self):
        return self.config.capsules_file

    def _get_patches_path(self):
        return self.config.memory_dir / "patches.jsonl"

    def get_nodes(self) -> list[MemoryNode]:
        local_nodes = self.get_local_nodes()
        internal_raw = self.storage.load_jsonl(self.config.internal_memory_dir / "nodes.jsonl")
        return local_nodes + [MemoryNode.from_dict(d) for d in internal_raw]

    def get_local_nodes(self) -> list[MemoryNode]:
        raw = self.storage.load_jsonl(self._get_nodes_path())
        return [MemoryNode.from_dict(d) for d in raw]

    def _append_event(self, event: dict[str, Any]) -> None:
        self.storage.append_jsonl(self._get_events_path(), event)

    def _save_events(self, events: list[dict[str, Any]]) -> None:
        self.storage.save_jsonl(self._get_events_path(), events)

    def _indexer(self) -> Any:
        if self.indexer is not None:
            return self.indexer
        from memory_os.core.core import MemoryOS
        self.indexer = MemoryOS(self.config)
        return self.indexer

    def sync_graph_nodes(self, removed: Iterable[str] = (), delete_db_only: bool = False) -> list[dict[str, str]]:
        """Index every node of the JSONL files. Returns the rows found only in the database.

        Those rows are kept unless delete_db_only is set: the database may hold their last copy.
        `removed` names nodes the caller has just taken out of the file, so they are deleted and not returned.
        """
        conn = self._indexer().get_connection()
        try:
            # Lock before reading the file: writers append to it first and index second, so a node
            # written meanwhile cannot look like a database-only one.
            conn.execute("BEGIN IMMEDIATE")
            nodes: dict[str, MemoryNode] = {}
            for node in self.get_nodes():
                nodes.setdefault(node.id, node)  # the first line of a duplicated id wins, as in search
            missing = [
                dict(row) for row in conn.execute("SELECT id, type, summary FROM graph_nodes ORDER BY id")
                if row["id"] not in nodes
            ]
            expected = set(removed)
            conn.executemany(
                "DELETE FROM graph_nodes WHERE id = ?",
                [(row["id"],) for row in missing if delete_db_only or row["id"] in expected],
            )
            conn.executemany(UPSERT_GRAPH_NODE, [
                (n.id, n.type, n.summary, n.status, n.freshness, n.trust, ",".join(n.tags) if n.tags else None)
                for n in nodes.values()
            ])
            conn.commit()
        finally:
            conn.close()
        return [row for row in missing if row["id"] not in expected]

    def sync_graph_edges(
        self, removed: Iterable[tuple[str, str, str]] = (), delete_db_only: bool = False
    ) -> list[dict[str, str]]:
        """The same contract as sync_graph_nodes, for edges."""
        conn = self._indexer().get_connection()
        try:
            conn.execute("BEGIN IMMEDIATE")
            edges = dict.fromkeys((e.source, e.target, e.type) for e in self.get_edges())
            missing = [
                tuple(row) for row in
                conn.execute("SELECT source, target, type FROM graph_edges ORDER BY source, target, type")
                if tuple(row) not in edges
            ]
            expected = set(removed)
            conn.executemany(
                "DELETE FROM graph_edges WHERE source = ? AND target = ? AND type = ?",
                [key for key in missing if delete_db_only or key in expected],
            )
            conn.executemany("INSERT OR IGNORE INTO graph_edges (source, target, type) VALUES (?, ?, ?)", list(edges))
            conn.commit()
        finally:
            conn.close()
        return [
            {"source": source, "target": target, "type": kind}
            for source, target, kind in missing if (source, target, kind) not in expected
        ]

    def sync_sqlite(self, delete_db_only: bool = False) -> DbOnlyRows:
        """Mirror canonical JSONL graph state into the SQLite search index."""
        return DbOnlyRows(
            nodes=self.sync_graph_nodes(delete_db_only=delete_db_only),
            edges=self.sync_graph_edges(delete_db_only=delete_db_only),
        )

    def get_edges(self) -> list[MemoryEdge]:
        raw = self.storage.load_jsonl(self._get_edges_path())
        return [MemoryEdge.from_dict(d) for d in raw]

    def get_events(self) -> list[dict[str, Any]]:
        return self.storage.load_jsonl(self._get_events_path())

    def emit_event(self, event: dict[str, Any], sync: bool = False) -> None:
        """Append a graph lifecycle event through the central mutation API."""
        self._append_event(event)
        if sync:
            self.sync_sqlite()

    def replace_events(self, events: list[dict[str, Any]], sync: bool = False) -> None:
        self._save_events(events)
        if sync:
            self.sync_sqlite()

    def replace_nodes(self, nodes: list[dict[str, Any] | MemoryNode], events: list[dict[str, Any]] | None = None) -> None:
        from memory_os.core.patch import RelationPatchStore
        patch = self._make_patch(
            operation="replace_nodes",
            target="memory/nodes.jsonl",
            payload={"nodes": [n.to_dict() if isinstance(n, MemoryNode) else dict(n) for n in nodes]},
            reason="replace canonical node set",
        )
        store = RelationPatchStore(self)
        patch_id = store.propose(patch)
        store.apply(patch_id, events=events)

    def replace_edges(self, edges: list[dict[str, Any] | MemoryEdge], events: list[dict[str, Any]] | None = None) -> None:
        from memory_os.core.patch import RelationPatchStore
        patch = self._make_patch(
            operation="replace_edges",
            target="memory/edges.jsonl",
            payload={"edges": [e.to_dict() if isinstance(e, MemoryEdge) else dict(e) for e in edges]},
            reason="replace canonical edge set",
        )
        store = RelationPatchStore(self)
        patch_id = store.propose(patch)
        store.apply(patch_id, events=events)

    def upsert_node(self, node: dict[str, Any] | MemoryNode, events: list[dict[str, Any]] | None = None) -> None:
        from memory_os.core.patch import RelationPatchStore
        raw = node.to_dict() if isinstance(node, MemoryNode) else dict(node)
        patch = self._make_patch(
            operation="upsert_node",
            target=raw.get("id", ""),
            patch_type=raw.get("type", "fact"),
            confidence=float(raw.get("confidence", 1.0) or 1.0),
            evidence=raw.get("evidence", []),
            payload={"node": raw},
            reason=f"upsert node {raw.get('id', '')}",
        )
        store = RelationPatchStore(self)
        patch_id = store.propose(patch)
        store.apply(patch_id, events=events)

    def upsert_edge(self, edge: dict[str, Any] | MemoryEdge, events: list[dict[str, Any]] | None = None) -> None:
        self.upsert_edge_with_protocol(edge, events=events)

    def upsert_edge_with_protocol(
        self,
        edge: dict[str, Any] | MemoryEdge,
        protocol_level: int | None = None,
        events: list[dict[str, Any]] | None = None,
    ) -> None:
        from memory_os.core.patch import RelationPatchStore
        raw = edge.to_dict() if isinstance(edge, MemoryEdge) else dict(edge)
        created_by_protocol, required_verification_protocol = self._edge_protocols(
            str(raw.get("type", "")),
            protocol_level,
        )
        patch = self._make_patch(
            operation="upsert_edge",
            source=raw.get("source", ""),
            target=raw.get("target", ""),
            patch_type=raw.get("type", ""),
            domain=raw.get("domain", ""),
            confidence=float(raw.get("confidence", 1.0) or 1.0),
            evidence=raw.get("evidence", []),
            payload={"edge": raw},
            reason=raw.get("reason", f"upsert edge {raw.get('source', '')}->{raw.get('target', '')}"),
            created_by_protocol=created_by_protocol,
            required_verification_protocol=required_verification_protocol,
        )
        store = RelationPatchStore(self)
        patch_id = store.propose(patch)
        store.apply(patch_id, events=events)

    def upsert_edges_batch(
        self,
        edges: list[dict[str, Any] | MemoryEdge],
        run_id: str,
        protocol_level: int,
        reason: str = "",
        events: list[dict[str, Any]] | None = None,
    ) -> str | None:
        """Write many edges as one patch and one atomic edges.jsonl rewrite."""
        from memory_os.core.patch import RelationPatchStore
        raws = [e.to_dict() if isinstance(e, MemoryEdge) else dict(e) for e in edges]
        if not raws:
            return None
        patch = self._make_patch(
            operation="upsert_edges",
            target="memory/edges.jsonl",
            patch_type="edges_batch",
            payload={"edges": raws, "run_id": run_id},
            reason=reason or f"edge batch {run_id} ({len(raws)} edges)",
            created_by_protocol=protocol_level,
            required_verification_protocol=protocol_level,
        )
        store = RelationPatchStore(self)
        patch_id = store.propose(patch)
        return patch_id if store.apply(patch_id, events=events) else None

    def _edge_protocols(self, edge_type: str, protocol_level: int | None) -> tuple[int, int]:
        if protocol_level is not None:
            return protocol_level, protocol_level

        contract = RelationContractRegistry().get_contract(edge_type)
        if contract and contract.deterministic:
            level = max(
                contract.default_protocol_level,
                contract.min_create_protocol,
                contract.min_verify_protocol,
            )
            return level, level
        return 0, 0

    def update_node(self, node_id: str, updates: dict[str, Any], events: list[dict[str, Any]] | None = None) -> bool:
        from memory_os.core.patch import RelationPatchStore
        patch = self._make_patch(
            operation="update_node",
            target=node_id,
            payload={"updates": dict(updates)},
            reason=f"update node {node_id}",
        )
        store = RelationPatchStore(self)
        patch_id = store.propose(patch)
        return store.apply(patch_id, events=events)

    def archive_nodes(self, nodes: list[dict[str, Any] | MemoryNode]) -> None:
        archive_path = self.config.memory_dir / "archived_nodes.jsonl"
        for node in nodes:
            raw = node.to_dict() if isinstance(node, MemoryNode) else dict(node)
            self.storage.append_jsonl(archive_path, raw)

    def archive_edges(self, edges: list[dict[str, Any] | MemoryEdge]) -> None:
        archive_path = self.config.memory_dir / "archived_edges.jsonl"
        for edge in edges:
            raw = edge.to_dict() if isinstance(edge, MemoryEdge) else dict(edge)
            self.storage.append_jsonl(archive_path, raw)

    def _make_patch(
        self,
        operation: str,
        target: str,
        patch_type: str = "fact",
        source: str = "",
        domain: str = "",
        confidence: float = 1.0,
        evidence: list[str] | None = None,
        payload: dict[str, Any] | None = None,
        reason: str = "",
        created_by_protocol: int = 0,
        required_verification_protocol: int = 0,
    ) -> Any:
        from memory_os.core.patch import RelationPatch
        return RelationPatch(
            operation=operation,
            source=source,
            target=target,
            type=patch_type,
            domain=domain,
            confidence=confidence,
            evidence=evidence or [],
            reason=reason,
            created_by_protocol=created_by_protocol,
            required_verification_protocol=required_verification_protocol,
            payload=payload or {},
        )

    def apply_patch(self, patch: Any, events: list[dict[str, Any]] | None = None, sync: bool = True) -> bool:
        """Apply a validated graph patch.

        This is the only public API that mutates the canonical memory graph
        files. JSONL remains the source of truth; SQLite is refreshed after
        node/edge mutations as a derived index.
        """
        changed_graph = False

        if patch.operation == "upsert_node":
            raw = dict(patch.payload.get("node") or {})
            if not raw:
                raw = {
                    "id": patch.target,
                    "type": patch.type,
                    "summary": patch.payload.get("summary", ""),
                    "evidence": patch.evidence,
                    "status": patch.payload.get("status", "draft"),
                    "freshness": patch.payload.get("freshness", now_local_iso(self.config)),
                    "trust": patch.payload.get("trust", "verified" if patch.confidence > 0.8 else "unverified"),
                    "domain": patch.domain,
                    "related_nodes": patch.payload.get("related_nodes", []),
                    "tags": patch.payload.get("tags", []),
                    "confidence": patch.confidence,
                }
            raw.setdefault("confidence", patch.confidence)
            nodes = self.storage.load_jsonl(self._get_nodes_path())
            replaced = False
            for idx, node in enumerate(nodes):
                if node.get("id") == raw.get("id"):
                    merged = dict(node)
                    merged.update(raw)
                    nodes[idx] = merged
                    replaced = True
                    break
            if replaced:
                self.storage.save_jsonl(self._get_nodes_path(), nodes)
            else:
                self.storage.append_jsonl(self._get_nodes_path(), raw)
            changed_graph = True

        elif patch.operation == "update_node":
            nodes = self.storage.load_jsonl(self._get_nodes_path())
            updates = dict(patch.payload.get("updates") or {})
            found = False
            for node in nodes:
                if node.get("id") == patch.target:
                    node.update(updates)
                    found = True
                    break
            if not found:
                return False
            self.storage.save_jsonl(self._get_nodes_path(), nodes)
            changed_graph = True

        elif patch.operation == "replace_nodes":
            if "changes" in patch.payload:
                from memory_os.core.patch import apply_keyed_changes
                current = self.storage.load_jsonl(self._get_nodes_path())
                nodes = apply_keyed_changes(current, patch.payload["changes"], lambda row: row.get("id"))
            else:
                nodes = [dict(n) for n in patch.payload.get("nodes", [])]
                kept_ids = {n.get("id") for n in nodes}
                patch.payload["removed"] = [
                    n.get("id") for n in self.storage.load_jsonl(self._get_nodes_path()) if n.get("id") not in kept_ids
                ]
            self.storage.save_jsonl(self._get_nodes_path(), nodes)
            changed_graph = True

        elif patch.operation == "upsert_edge":
            raw = dict(patch.payload.get("edge") or {})
            if not raw:
                raw = {
                    "source": patch.source,
                    "target": patch.target,
                    "type": patch.type,
                    "domain": patch.domain,
                    "confidence": patch.confidence,
                    "evidence": patch.evidence,
                    "reason": patch.reason,
                    "origin": patch.payload.get("origin", ""),
                }
            edges = self.storage.load_jsonl(self._get_edges_path())
            key = (raw.get("source"), raw.get("target"), raw.get("type"))
            replaced = False
            for idx, edge in enumerate(edges):
                if (edge.get("source"), edge.get("target"), edge.get("type")) == key:
                    merged = dict(edge)
                    merged.update(raw)
                    edges[idx] = merged
                    replaced = True
                    break
            if replaced:
                self.storage.save_jsonl(self._get_edges_path(), edges)
            else:
                self.storage.append_jsonl(self._get_edges_path(), raw)
            changed_graph = True

        elif patch.operation == "upsert_edges":
            edges = self.storage.load_jsonl(self._get_edges_path())
            index_by_key = {
                (e.get("source"), e.get("target"), e.get("type")): idx for idx, e in reversed(list(enumerate(edges)))
            }
            for raw in patch.payload.get("edges") or []:
                key = (raw.get("source"), raw.get("target"), raw.get("type"))
                if key in index_by_key:
                    merged = dict(edges[index_by_key[key]])
                    merged.update(raw)
                    edges[index_by_key[key]] = merged
                else:
                    index_by_key[key] = len(edges)
                    edges.append(dict(raw))
            # One atomic rewrite: a run either lands completely or not at all.
            self.storage.save_jsonl(self._get_edges_path(), edges)
            changed_graph = True

        elif patch.operation == "delete_edges":
            keys = {tuple(key) for key in patch.payload.get("keys") or []}
            edges = self.storage.load_jsonl(self._get_edges_path())
            kept = [e for e in edges if (e.get("source"), e.get("target"), e.get("type")) not in keys]
            if len(kept) == len(edges):
                return False
            self.storage.save_jsonl(self._get_edges_path(), kept)
            changed_graph = True

        elif patch.operation == "delete_edge_soft":
            edges = self.storage.load_jsonl(self._get_edges_path())
            new_edges = [
                e for e in edges
                if not (e.get("source") == patch.source and e.get("target") == patch.target and e.get("type") == patch.type)
            ]
            if len(new_edges) == len(edges):
                return False
            self.storage.save_jsonl(self._get_edges_path(), new_edges)
            changed_graph = True

        elif patch.operation == "replace_edges":
            if "changes" in patch.payload:
                from memory_os.core.patch import apply_keyed_changes
                current = self.storage.load_jsonl(self._get_edges_path())
                edges = apply_keyed_changes(
                    current, patch.payload["changes"], lambda row: [row.get("source"), row.get("target"), row.get("type")]
                )
            else:
                edges = [dict(e) for e in patch.payload.get("edges", [])]
                kept_keys = {(e.get("source"), e.get("target"), e.get("type")) for e in edges}
                patch.payload["removed"] = [
                    key for e in self.storage.load_jsonl(self._get_edges_path())
                    if (key := (e.get("source"), e.get("target"), e.get("type"))) not in kept_keys
                ]
            self.storage.save_jsonl(self._get_edges_path(), edges)
            changed_graph = True

        elif patch.operation == "replace_events":
            events_payload = [dict(e) for e in patch.payload.get("events", [])]
            self.storage.save_jsonl(self._get_events_path(), events_payload)

        elif patch.operation == "deprecate_node":
            nodes = self.storage.load_jsonl(self._get_nodes_path())
            found = False
            now = now_local_iso(self.config)
            for node in nodes:
                if node.get("id") == patch.target:
                    node["status"] = patch.payload.get("status", "stale")
                    node["valid_until"] = patch.payload.get("valid_until", now)
                    node["freshness"] = patch.payload.get("freshness", now)
                    found = True
                    break
            if not found:
                return False
            self.storage.save_jsonl(self._get_nodes_path(), nodes)
            changed_graph = True

        elif patch.operation == "restore_edge":
            keys = {tuple(key) for key in patch.payload.get("keys") or []}
            edges = [
                e for e in self.storage.load_jsonl(self._get_edges_path())
                if (e.get("source"), e.get("target"), e.get("type")) not in keys
            ]
            _reinsert_rows(edges, patch.payload.get("rows") or [])
            self.storage.save_jsonl(self._get_edges_path(), edges)
            changed_graph = True

        elif patch.operation == "restore_node":
            ids = set(patch.payload.get("ids") or [patch.payload.get("id")])
            nodes = [n for n in self.storage.load_jsonl(self._get_nodes_path()) if n.get("id") not in ids]
            _reinsert_rows(nodes, patch.payload.get("rows") or [])
            self.storage.save_jsonl(self._get_nodes_path(), nodes)
            changed_graph = True

        else:
            raise ValueError(f"Unsupported RelationPatch operation: {patch.operation}")

        for event in events or []:
            self._append_event(event)

        if changed_graph and sync:
            sync_index(self, [patch])
        return True

    def get_task_capsules(self) -> list[TaskCapsule]:
        raw = self.storage.load_jsonl(self._get_capsules_path())
        return [TaskCapsule.from_dict(d) for d in raw]

    def add_task_capsule(self, capsule: TaskCapsule) -> None:
        self.storage.append_jsonl(self._get_capsules_path(), capsule.to_dict())

    def get_patches(self) -> list[Any]:
        from memory_os.core.patch import RelationPatch
        raw = self.storage.load_jsonl(self._get_patches_path())
        deduped = {}
        for d in raw:
            patch = RelationPatch.from_dict(d)
            deduped[patch.id] = patch
        return list(deduped.values())

    def find_patch(self, patch_id: str) -> Any | None:
        """Latest persisted state of one patch, streamed so cost does not scale with parsed history."""
        from memory_os.core.patch import RelationPatch
        found = None
        for d in self.storage.iter_jsonl(self._get_patches_path(), contains=patch_id):
            if d.get("id") == patch_id:
                found = d
        return RelationPatch.from_dict(found) if found is not None else None

    def save_patch(self, patch: Any) -> None:
        self.storage.append_jsonl(self._get_patches_path(), asdict(patch))

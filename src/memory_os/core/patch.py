from dataclasses import dataclass, field
import json
from pathlib import Path
from typing import List, Dict, Any, Optional
import uuid


class PatchValidationError(Exception):
    """Raised when a RelationPatch fails contract validation."""


@dataclass
class RelationPatch:
    """Represents a proposed change to the Memory OS graph."""
    operation: str  # "upsert_edge", "delete_edge_soft", "upsert_node", "deprecate_node"
    source: str
    target: str
    type: str
    domain: str
    confidence: float
    evidence: List[str]
    reason: str
    created_by_protocol: int
    required_verification_protocol: int
    payload: Dict[str, Any] = field(default_factory=dict)
    id: str = field(default_factory=lambda: str(uuid.uuid4()))
    status: str = "pending"  # pending, applied, rejected, rolled_back

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "RelationPatch":
        return cls(
            operation=data.get("operation", ""),
            source=data.get("source", ""),
            target=data.get("target", ""),
            type=data.get("type", ""),
            domain=data.get("domain", ""),
            confidence=float(data.get("confidence", 0.0) or 0.0),
            evidence=data.get("evidence", []),
            reason=data.get("reason", ""),
            created_by_protocol=int(data.get("created_by_protocol", 0) or 0),
            required_verification_protocol=int(data.get("required_verification_protocol", 0) or 0),
            payload=data.get("payload", {}),
            id=data.get("id") or str(uuid.uuid4()),
            status=data.get("status", "pending")
        )


_EDGE_DIFF_OPERATIONS = {"upsert_edge", "upsert_edges", "delete_edge_soft", "delete_edges", "restore_edge"}
_NODE_DIFF_OPERATIONS = {"upsert_node", "deprecate_node", "update_node", "restore_node"}
_CONTRACT_EDGE_OPERATIONS = {"upsert_edge", "delete_edge_soft"}


class RelationPatchStore:
    """Manages the proposal, application, and rollback of relation patches."""

    def __init__(self, repository: Any, registry: Any = None):
        self.repository = repository
        if registry is None:
            from memory_os.core.registry import RelationContractRegistry
            registry = RelationContractRegistry()
        self.registry = registry
        # Only patches touched through this store are cached; anything else is
        # streamed from patches.jsonl on demand so init cost is O(1) in history size.
        self._patches: Dict[str, RelationPatch] = {}

    def _lookup(self, patch_id: str) -> Optional[RelationPatch]:
        patch = self._patches.get(patch_id)
        if patch is None:
            patch = self.repository.find_patch(patch_id)
            if patch is not None:
                self._patches[patch_id] = patch
        return patch

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _contract_types(self, patch: RelationPatch) -> List[str]:
        if self.registry is None:
            return []
        if patch.operation == "upsert_edges":
            return sorted({str(edge.get("type", "")) for edge in patch.payload.get("edges") or []})
        if patch.operation in _CONTRACT_EDGE_OPERATIONS:
            return [patch.type]
        return []

    def _validate_propose(self, patch: RelationPatch) -> None:
        """Raise PatchValidationError if the patch cannot be proposed."""
        for edge_type in self._contract_types(patch):
            contract = self.registry.get_contract(edge_type)
            if contract is None:
                raise PatchValidationError(
                    f"Unknown relation type '{edge_type}'. "
                    "Register it in RelationContractRegistry before proposing patches."
                )
            if patch.created_by_protocol < contract.min_create_protocol:
                raise PatchValidationError(
                    f"Patch for '{edge_type}' requires protocol >= {contract.min_create_protocol} "
                    f"to create, but agent has protocol {patch.created_by_protocol}."
                )

    def _validate_apply(self, patch: RelationPatch) -> None:
        """Raise PatchValidationError if the patch cannot be applied."""
        for edge_type in self._contract_types(patch):
            contract = self.registry.get_contract(edge_type)
            if contract is None:
                raise PatchValidationError(
                    f"Unknown relation type '{edge_type}'. Cannot apply patch."
                )
            if patch.required_verification_protocol < contract.min_verify_protocol:
                raise PatchValidationError(
                    f"Patch for '{edge_type}' requires verification protocol >= "
                    f"{contract.min_verify_protocol}, but patch declares "
                    f"{patch.required_verification_protocol}."
                )

    def _snapshot_before_apply(self, patch: RelationPatch) -> Dict[str, Any]:
        """Capture only the rows the patch can touch, never the whole graph."""
        compact = "changes" in (patch.payload or {})
        if patch.operation in _EDGE_DIFF_OPERATIONS or (patch.operation == "replace_edges" and compact):
            keys = _edge_keys(patch)
            edges = self.repository.storage.load_jsonl(self.repository._get_edges_path())
            rows = [
                {"index": idx, "row": edge}
                for idx, edge in enumerate(edges)
                if (edge.get("source"), edge.get("target"), edge.get("type")) in keys
            ]
            return {"edge_diff": {"keys": [list(k) for k in sorted(keys)], "rows": rows}}
        if patch.operation in _NODE_DIFF_OPERATIONS or (patch.operation == "replace_nodes" and compact):
            ids = _node_ids(patch)
            nodes = self.repository.storage.load_jsonl(self.repository._get_nodes_path())
            rows = [{"index": idx, "row": node} for idx, node in enumerate(nodes) if node.get("id") in ids]
            return {"node_diff": {"ids": sorted(ids), "rows": rows}}
        if patch.operation == "replace_nodes":
            get_nodes = getattr(self.repository, "get_local_nodes", self.repository.get_nodes)
            return {
                "nodes": [
                    node.to_dict() if hasattr(node, "to_dict") else dict(node)
                    for node in get_nodes()
                ]
            }
        if patch.operation == "replace_edges":
            return {
                "edges": [
                    edge.to_dict() if hasattr(edge, "to_dict") else dict(edge)
                    for edge in self.repository.get_edges()
                ]
            }
        if patch.operation == "replace_events":
            return {"events": [dict(event) for event in self.repository.get_events()]}
        return {}

    def _apply_rollback_snapshot(self, patch: RelationPatch, snapshot: Dict[str, Any]) -> bool:
        if not snapshot:
            return False

        if "edge_diff" in snapshot:
            diff = snapshot["edge_diff"]
            source, target, edge_type = diff["keys"][0] if len(diff["keys"]) == 1 else ("", "", "")
            rollback_patch = self.repository._make_patch(
                operation="restore_edge",
                source=source,
                target=target,
                patch_type=edge_type,
                payload={"keys": diff["keys"], "rows": diff["rows"]},
                reason=f"rollback patch {patch.id}",
            )
        elif "node_diff" in snapshot:
            diff = snapshot["node_diff"]
            # "id" is the single-node form written by releases before multi-id diffs.
            ids = diff.get("ids") or [diff["id"]]
            rollback_patch = self.repository._make_patch(
                operation="restore_node",
                target=ids[0] if len(ids) == 1 else "memory/nodes.jsonl",
                payload={"ids": ids, "rows": diff["rows"]},
                reason=f"rollback patch {patch.id}",
            )
        elif "nodes" in snapshot:
            rollback_patch = self.repository._make_patch(
                operation="replace_nodes",
                target="memory/nodes.jsonl",
                payload={"nodes": snapshot["nodes"]},
                reason=f"rollback patch {patch.id}",
            )
        elif "edges" in snapshot:
            rollback_patch = self.repository._make_patch(
                operation="replace_edges",
                target="memory/edges.jsonl",
                payload={"edges": snapshot["edges"]},
                reason=f"rollback patch {patch.id}",
            )
        elif "events" in snapshot:
            rollback_patch = self.repository._make_patch(
                operation="replace_events",
                target="memory/events.jsonl",
                payload={"events": snapshot["events"]},
                reason=f"rollback patch {patch.id}",
            )
        else:
            return False

        from memory_os.core.config import now_local_iso

        applied = self.repository.apply_patch(rollback_patch, events=[{
            "event": "memory.patch.rolled_back",
            "node_id": patch.target or patch.source,
            "claim": f"Rolled back relation patch {patch.id}",
            "evidence": patch.evidence,
            "validator": "relation_patch_store",
            "status": "accepted",
            "patch_id": patch.id,
            "rolled_back_patch_id": patch.id,
            "timestamp": now_local_iso(getattr(self.repository, "config", None)),
        }])
        return applied

    def _load_archived_rollback_snapshot(self, patch: RelationPatch) -> Optional[Dict[str, Any]]:
        payload = patch.payload if isinstance(patch.payload, dict) else {}
        archive_ref = payload.get("_rollback_archive")
        if not archive_ref:
            return None
        archive_path = Path(str(archive_ref))
        if not archive_path.is_absolute():
            archive_path = self.repository.config.root_dir / archive_path
        if not archive_path.exists():
            return None
        try:
            with open(archive_path, "r", encoding="utf-8") as handle:
                rows = [json.loads(line) for line in handle if patch.id in line]
            for row in rows:
                if row.get("patch_id") != patch.id:
                    continue
                snapshot = row.get("rollback")
                if isinstance(snapshot, dict):
                    return snapshot
        except (OSError, json.JSONDecodeError):
            return None
        return None

    def _patch_event(self, patch: RelationPatch) -> Dict[str, Any]:
        from memory_os.core.config import now_local_iso
        return {
            "event": f"memory.patch.{patch.operation}",
            "node_id": patch.target or patch.source,
            "claim": patch.reason or f"Applied relation patch {patch.id}",
            "evidence": patch.evidence,
            "validator": "relation_patch_store",
            "status": "accepted",
            "patch_id": patch.id,
            **({"run_id": patch.payload["run_id"]} if patch.payload.get("run_id") else {}),
            "timestamp": now_local_iso(getattr(self.repository, "config", None)),
        }

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def propose(self, patch: RelationPatch) -> str:
        """Validate and record a new patch. Returns the patch ID.

        Raises PatchValidationError if the proposing agent's protocol level is
        below the contract's min_create_protocol for this relation type.
        """
        self._validate_propose(patch)
        _compact_replace(self.repository, patch)
        self._patches[patch.id] = patch
        self.repository.save_patch(patch)
        return patch.id

    def apply(self, patch_id: str, events: Optional[List[Dict[str, Any]]] = None) -> bool:
        """Apply a pending patch after verifying it meets the contract's verification threshold.

        Raises PatchValidationError if required_verification_protocol is below
        the contract's min_verify_protocol for this relation type.
        Returns False if the patch is not found or is not in pending state.
        """
        patch = self._lookup(patch_id)
        if not patch:
            return False

        if patch.status != "pending":
            return False

        self._validate_apply(patch)
        snapshot = self._snapshot_before_apply(patch)
        if snapshot:
            patch.payload["_rollback"] = snapshot

        all_events = [self._patch_event(patch)]
        if events:
            all_events.extend(events)
        applied = self.repository.apply_patch(patch, events=all_events)
        if not applied:
            return False

        patch.status = "applied"
        self.repository.save_patch(patch)
        return True

    def apply_many(self, patch_ids: List[str], events: Optional[List[Dict[str, Any]]] = None) -> bool:
        """Apply multiple pending patches and refresh derived indexes once.

        This keeps multi-file graph mutations closer together without changing
        the underlying JSONL source-of-truth format.
        """
        patches = []
        for patch_id in patch_ids:
            patch = self._lookup(patch_id)
            if not patch or patch.status != "pending":
                return False
            self._validate_apply(patch)
            patches.append(patch)

        for idx, patch in enumerate(patches):
            snapshot = self._snapshot_before_apply(patch)
            if snapshot:
                patch.payload["_rollback"] = snapshot
            patch_events = [self._patch_event(patch)]
            if events and idx == len(patches) - 1:
                patch_events.extend(events)
            applied = self.repository.apply_patch(patch, events=patch_events, sync=False)
            if not applied:
                return False
            patch.status = "applied"
            self.repository.save_patch(patch)

        from memory_os.modules.search import MemorySearcher
        searcher = MemorySearcher(config=self.repository.config, repository=self.repository)
        for patch in patches:
            searcher.incremental_sync(patch)
        return True

    def rollback(self, patch_id: str) -> bool:
        """Restore the rows the patch touched and mark it rolled back.

        Diff snapshots restore only the touched key, so later patches on other
        keys survive; legacy full snapshots still replace the whole file.
        """
        patch = self._lookup(patch_id)
        if not patch:
            return False

        if patch.status != "applied":
            return False

        snapshot = patch.payload.get("_rollback")
        if not isinstance(snapshot, dict):
            snapshot = self._load_archived_rollback_snapshot(patch)
        if not isinstance(snapshot, dict):
            return False
        if not self._apply_rollback_snapshot(patch, snapshot):
            return False
        patch.status = "rolled_back"
        self.repository.save_patch(patch)
        return True

    def get_patch(self, patch_id: str) -> Optional[RelationPatch]:
        return self._lookup(patch_id)


def _edge_keys(patch: RelationPatch) -> set:
    if patch.operation in ("restore_edge", "delete_edges"):
        return {tuple(key) for key in patch.payload.get("keys") or []}
    if patch.operation == "replace_edges":
        return {tuple(change["key"]) for change in patch.payload.get("changes") or []}
    if patch.operation == "upsert_edges":
        return {(e.get("source"), e.get("target"), e.get("type")) for e in patch.payload.get("edges") or []}
    raw = patch.payload.get("edge") if patch.operation == "upsert_edge" else None
    if raw:
        return {(raw.get("source"), raw.get("target"), raw.get("type"))}
    return {(patch.source, patch.target, patch.type)}


def _node_ids(patch: RelationPatch) -> set:
    if patch.operation == "restore_node":
        return set(patch.payload.get("ids") or [patch.payload.get("id", "")])
    if patch.operation == "replace_nodes":
        return {change["key"] for change in patch.payload.get("changes") or []}
    if patch.operation == "upsert_node":
        raw = patch.payload.get("node")
        if raw:
            return {raw.get("id", "")}
    return {patch.target}


def _node_key(row: Dict[str, Any]) -> Any:
    return row.get("id")


def _edge_row_key(row: Dict[str, Any]) -> Any:
    return [row.get("source"), row.get("target"), row.get("type")]


def apply_keyed_changes(current: List[Dict[str, Any]], changes: List[Dict[str, Any]], keyfn) -> List[Dict[str, Any]]:
    """Replace every row of each changed key at its first position; new keys go last."""
    by_key = {_hashable(change["key"]): change["rows"] for change in changes}
    out: List[Dict[str, Any]] = []
    placed = set()
    for row in current:
        key = _hashable(keyfn(row))
        if key in by_key:
            if key not in placed:
                out.extend(dict(r) for r in by_key[key])
                placed.add(key)
            continue
        out.append(row)
    for change in changes:
        key = _hashable(change["key"])
        if key not in placed:
            out.extend(dict(r) for r in change["rows"])
            placed.add(key)
    return out


def _hashable(key: Any) -> Any:
    return tuple(key) if isinstance(key, list) else key


def _keyed_changes(current: List[Dict[str, Any]], desired: List[Dict[str, Any]], keyfn) -> List[Dict[str, Any]]:
    def grouped(rows):
        groups: Dict[Any, List[Dict[str, Any]]] = {}
        order: List[Any] = []
        for row in rows:
            key = _hashable(keyfn(row))
            if key not in groups:
                groups[key] = []
                order.append((key, keyfn(row)))
            groups[key].append(row)
        return groups, order

    cur_groups, cur_order = grouped(current)
    new_groups, new_order = grouped(desired)
    seen = set()
    changes = []
    for key, raw_key in new_order + cur_order:
        if key in seen:
            continue
        seen.add(key)
        if cur_groups.get(key) != new_groups.get(key):
            changes.append({"key": raw_key, "rows": new_groups.get(key, [])})
    return changes


def _compact_replace(repository: Any, patch: RelationPatch) -> None:
    """Store a replace_nodes/replace_edges patch as keyed changes when that reproduces the target exactly.

    Callers hand over the whole desired file; persisting it (twice, pending +
    applied) made every lifecycle transition grow patches.jsonl by O(graph).
    """
    if patch.operation == "replace_nodes" and "nodes" in patch.payload:
        field, path, keyfn = "nodes", repository._get_nodes_path(), _node_key
    elif patch.operation == "replace_edges" and "edges" in patch.payload:
        field, path, keyfn = "edges", repository._get_edges_path(), _edge_row_key
    else:
        return
    storage = getattr(repository, "storage", None)
    if storage is None:
        return
    desired = [dict(row) for row in patch.payload[field]]
    current = storage.load_jsonl(path)
    changes = _keyed_changes(current, desired, keyfn)
    if apply_keyed_changes(current, changes, keyfn) != desired:
        return
    patch.payload = {k: v for k, v in patch.payload.items() if k != field}
    patch.payload["changes"] = changes

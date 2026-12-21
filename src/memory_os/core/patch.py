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
        if patch.operation in _EDGE_DIFF_OPERATIONS:
            keys = _edge_keys(patch)
            edges = self.repository.storage.load_jsonl(self.repository._get_edges_path())
            rows = [
                {"index": idx, "row": edge}
                for idx, edge in enumerate(edges)
                if (edge.get("source"), edge.get("target"), edge.get("type")) in keys
            ]
            return {"edge_diff": {"keys": [list(k) for k in sorted(keys)], "rows": rows}}
        if patch.operation in _NODE_DIFF_OPERATIONS:
            node_id = _node_id(patch)
            nodes = self.repository.storage.load_jsonl(self.repository._get_nodes_path())
            rows = [{"index": idx, "row": node} for idx, node in enumerate(nodes) if node.get("id") == node_id]
            return {"node_diff": {"id": node_id, "rows": rows}}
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
            rollback_patch = self.repository._make_patch(
                operation="restore_node",
                target=diff["id"],
                payload={"id": diff["id"], "rows": diff["rows"]},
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
    if patch.operation == "upsert_edges":
        return {(e.get("source"), e.get("target"), e.get("type")) for e in patch.payload.get("edges") or []}
    raw = patch.payload.get("edge") if patch.operation == "upsert_edge" else None
    if raw:
        return {(raw.get("source"), raw.get("target"), raw.get("type"))}
    return {(patch.source, patch.target, patch.type)}


def _node_id(patch: RelationPatch) -> str:
    if patch.operation == "restore_node":
        return patch.payload.get("id", "")
    if patch.operation == "upsert_node":
        raw = patch.payload.get("node")
        if raw:
            return raw.get("id", "")
    return patch.target

"""Deterministic, patch-backed edge primitives: explicit add and targeted removal."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from memory_os.core.patch import RelationPatchStore
from memory_os.core.registry import RelationContractRegistry
from memory_os.core.repository import MemoryRepository

EdgeKey = Tuple[str, str, str]
DEFAULT_RELATION = "depends_on"


class EdgeOpError(ValueError):
    pass


@dataclass
class EdgeOpResult:
    run_id: str
    keys: List[EdgeKey] = field(default_factory=list)
    patch_id: Optional[str] = None
    dry_run: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "run_id": self.run_id,
            "patch_id": self.patch_id,
            "dry_run": self.dry_run,
            "count": len(self.keys),
            "edges": [{"source": s, "target": t, "type": ty} for s, t, ty in self.keys],
        }


def parse_relation_spec(spec: str, registry: Optional[RelationContractRegistry] = None) -> Tuple[str, str]:
    """`<id>[:<type>]` -> (id, type).

    Node ids may contain ':' themselves, so the suffix counts as a type only
    when it names a registered relation; otherwise the whole spec is the id.
    """
    registry = registry or RelationContractRegistry()
    spec = spec.strip()
    node_id, sep, suffix = spec.rpartition(":")
    if sep and node_id and registry.get_contract(suffix) is not None:
        return node_id, suffix
    return spec, DEFAULT_RELATION


def _node_ids(repo: MemoryRepository) -> Set[str]:
    return {n.id for n in repo.get_nodes()}


def _protocol_for(edge_types: Sequence[str], protocol_level: Optional[int], repo: MemoryRepository) -> int:
    if protocol_level is not None:
        return protocol_level
    return max(repo._edge_protocols(t, None)[0] for t in edge_types)


def add_edges(
    repo: MemoryRepository,
    edges: Sequence[Dict[str, Any]],
    protocol_level: Optional[int] = None,
    extra_node_ids: Sequence[str] = (),
    dry_run: bool = False,
) -> EdgeOpResult:
    """Validate everything first, then write all edges as one atomic patch."""
    registry = RelationContractRegistry()
    known = _node_ids(repo) | set(extra_node_ids)
    run_id = f"edge-add-{uuid.uuid4().hex[:12]}"
    rows: Dict[EdgeKey, Dict[str, Any]] = {}
    for raw in edges:
        source, target, edge_type = raw["source"], raw["target"], raw.get("type") or DEFAULT_RELATION
        if source == target:
            raise EdgeOpError(f"self-loop not allowed: {source}")
        missing = [nid for nid in (source, target) if nid not in known]
        if missing:
            raise EdgeOpError(f"unknown node id(s): {', '.join(missing)}")
        if registry.get_contract(edge_type) is None:
            raise EdgeOpError(f"unknown relation type '{edge_type}'")
        rows[(source, target, edge_type)] = {
            "source": source,
            "target": target,
            "type": edge_type,
            "confidence": float(raw.get("confidence", 1.0)),
            "evidence": list(raw.get("evidence") or []),
            "reason": raw.get("reason") or "explicit",
            "origin": "EXPLICIT",
        }
    if not rows:
        raise EdgeOpError("no edges given")
    keys = sorted(rows)
    level = _protocol_for([k[2] for k in keys], protocol_level, repo)
    _check_protocol(registry, [k[2] for k in keys], level)
    result = EdgeOpResult(run_id=run_id, keys=keys, dry_run=dry_run)
    if dry_run:
        return result
    result.patch_id = repo.upsert_edges_batch(
        [rows[k] for k in keys], run_id=run_id, protocol_level=level, reason=f"explicit edges {run_id}",
    )
    if not result.patch_id:
        raise EdgeOpError("edge patch was not applied")
    return result


def _check_protocol(registry: RelationContractRegistry, edge_types: Sequence[str], level: int) -> None:
    for edge_type in set(edge_types):
        contract = registry.get_contract(edge_type)
        needed = max(contract.min_create_protocol, contract.min_verify_protocol)
        if level < needed:
            raise EdgeOpError(f"relation '{edge_type}' needs --protocol >= {needed} (got {level})")


def _run_edge_keys(repo: MemoryRepository, run_id: str) -> Set[EdgeKey]:
    keys: Set[EdgeKey] = set()
    for row in repo.storage.iter_jsonl(repo._get_patches_path(), contains=run_id):
        payload = row.get("payload") or {}
        if row.get("operation") == "upsert_edges" and payload.get("run_id") == run_id:
            keys |= {(e.get("source"), e.get("target"), e.get("type")) for e in payload.get("edges") or []}
    return keys


def remove_edges(
    repo: MemoryRepository,
    key: Optional[EdgeKey] = None,
    reason: Optional[str] = None,
    run_id: Optional[str] = None,
    dry_run: bool = False,
) -> EdgeOpResult:
    """Remove edges matching ALL given selectors, as one patch with a per-key rollback diff."""
    if key is None and reason is None and run_id is None:
        raise EdgeOpError("give (source, target, type), --reason or --run-id")
    run_keys = _run_edge_keys(repo, run_id) if run_id else None
    if run_id and not run_keys:
        raise EdgeOpError(f"no edge batch recorded for run id '{run_id}'")

    matched: Set[EdgeKey] = set()
    for edge in repo.storage.load_jsonl(repo._get_edges_path()):
        edge_key = (edge.get("source"), edge.get("target"), edge.get("type"))
        if key is not None and edge_key != key:
            continue
        if reason is not None and edge.get("reason") != reason:
            continue
        if run_keys is not None and edge_key not in run_keys:
            continue
        matched.add(edge_key)

    op_id = f"edge-remove-{uuid.uuid4().hex[:12]}"
    result = EdgeOpResult(run_id=op_id, keys=sorted(matched), dry_run=dry_run)
    if dry_run or not matched:
        return result
    selector = {k: v for k, v in (("key", list(key) if key else None), ("reason", reason), ("run_id", run_id)) if v}
    patch = repo._make_patch(
        operation="delete_edges",
        target="memory/edges.jsonl",
        patch_type="edges_batch",
        payload={"keys": [list(k) for k in result.keys], "run_id": op_id, "selector": selector},
        reason=f"remove {len(result.keys)} edge(s) by {', '.join(sorted(selector))}",
    )
    store = RelationPatchStore(repo)
    patch_id = store.propose(patch)
    if not store.apply(patch_id):
        raise EdgeOpError("edge removal patch was not applied")
    result.patch_id = patch_id
    return result

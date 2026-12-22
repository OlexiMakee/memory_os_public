"""
Link Inferrer — automatic edge discovery for the Memory OS graph.

Inference cascade (method="cascade", the new default):
  Stage 0 — algorithmic, zero cost, zero heat:
              BM25 inverted-index text similarity
              structural ID-hierarchy edges
              tag co-occurrence edges
              temporal-proximity edges
  Stage 1 — local embedding model, opt-in (resource_mode≥normal) [stub — coming next]
  Stage 2 — local LM edge-type refinement   (resource_mode=max)  [stub — coming next]
  Stage 3 — cloud LLM on remaining unlinked nodes (--method llm/both)

Legacy method aliases: text, llm, both  (still work as before).
resource_mode: quiet | normal | max  (read from config, overridable via CLI flag).
"""

from __future__ import annotations

import json
import uuid
import sys
from pathlib import Path

from memory_os.core.config import MemoryOSConfig
from memory_os.core.logger import get_logger
from memory_os.core.models import MemoryEdge
from memory_os.core.telemetry import create_llm_service
from memory_os.toolkit.link_llm import (
    infer_llm,
    refine_edge_types_lm,
)
from memory_os.toolkit.link_scoring import (
    _DRY_RUN_EDGE_LIMIT,
    _MAX_NEW_EDGES_PER_NODE,
    _edge_protocol_level,
    _is_linkable_node,
    _is_unanchored_code_link,
    _limit_edges_by_degree,
    infer_bm25,
    infer_embeddings,
    infer_structural,
    infer_tags,
    infer_temporal,
    infer_text,
)

logger = get_logger(__name__)


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------

class LinkInferrer:
    def __init__(self, config: MemoryOSConfig):
        self.config = config
        self.nodes_path = Path(config.memory_dir) / "nodes.jsonl"
        self.edges_path = Path(config.memory_dir) / "edges.jsonl"
        from memory_os.core.repository import MemoryRepository
        from memory_os.core.storage import FileSystemMemoryStorage
        self.repository = MemoryRepository(FileSystemMemoryStorage(), config)
        self.llm = create_llm_service(config)
        self.proposed: list[MemoryEdge] = []

    def _load_nodes(self) -> list[dict]:
        nodes = []
        if self.nodes_path.exists():
            with open(self.nodes_path, encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line:
                        nodes.append(json.loads(line))
        return nodes

    def _load_existing_pairs(self) -> set[tuple[str, str]]:
        pairs: set[tuple[str, str]] = set()
        if self.edges_path.exists():
            with open(self.edges_path, encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line:
                        e = json.loads(line)
                        pairs.add((e["source"], e["target"]))
        return pairs

    def _write_edges(
        self,
        edges: list[MemoryEdge],
        existing_pairs: set[tuple[str, str]],
        run_id: str,
        method: str = "",
    ) -> int:
        """All-or-nothing: one patch, one atomic edges.jsonl rewrite, tagged with run_id."""
        batch: list[MemoryEdge] = []
        for e in edges:
            if (e.source, e.target) in existing_pairs:
                continue
            if not e.origin:
                e.origin = "INFERRED"
            batch.append(e)
            existing_pairs.add((e.source, e.target))
        if not batch:
            return 0
        protocol_level = max(_edge_protocol_level(e.type) for e in batch)
        patch_id = self.repository.upsert_edges_batch(
            batch,
            run_id=run_id,
            protocol_level=protocol_level,
            reason=f"link-infer {method} run {run_id}: {len(batch)} edges",
        )
        return len(batch) if patch_id else 0

    def run(
        self,
        method: str = "cascade",
        resource_mode: str | None = None,
        dry_run: bool = False,
        min_score: float = 0.3,
        provider: str | None = None,
        model: str | None = None,
        batch_size: int = 60,
        exclude_types: set[str] | None = None,
        focus_nodes: list[str] | None = None,
        keep_code_links: bool = False,
    ) -> int:
        # resource_mode: CLI flag > config value > default "normal"
        rmode = resource_mode or self.config.resource_mode

        nodes = self._load_nodes()
        if not nodes:
            print("No nodes found in memory/nodes.jsonl")
            return 1

        focus_ids: set[str] = set(focus_nodes or [])
        unknown = sorted(focus_ids - {n["id"] for n in nodes})
        if unknown:
            print(f"Unknown node id(s) for --node: {', '.join(unknown)}", file=sys.stderr)
            return 2

        # Filter before any processing
        before = len(nodes)
        nodes = [n for n in nodes if _is_linkable_node(n)]
        if exclude_types:
            nodes = [n for n in nodes if n.get("type") not in exclude_types]
        skipped = before - len(nodes)
        if skipped:
            print(f"Skipped {skipped} nodes (indexable=false or excluded type).")

        existing_pairs = self._load_existing_pairs()
        committed_pairs = set(existing_pairs)
        print(f"Loaded {len(nodes)} nodes, {len(existing_pairs)} existing edges.")
        if focus_ids:
            print(f"Scoped to {len(focus_ids)} node(s): only edges incident to them are proposed.")

        all_candidates: list[MemoryEdge] = []

        # ── Cascade (new default) ────────────────────────────────────────────
        if method == "cascade":
            # Stage 0: algorithmic — always runs, zero cost
            print("Stage 0: algorithmic inference (BM25, structural, tags, temporal)...")

            bm25_edges = infer_bm25(nodes, set(existing_pairs), focus_ids=focus_ids)
            print(f"  BM25:       {len(bm25_edges):4d} candidates")
            all_candidates.extend(bm25_edges)
            for e in bm25_edges:
                existing_pairs.add((e.source, e.target))

            struct_edges = infer_structural(nodes, set(existing_pairs), focus_ids=focus_ids)
            print(f"  Structural: {len(struct_edges):4d} candidates")
            all_candidates.extend(struct_edges)
            for e in struct_edges:
                existing_pairs.add((e.source, e.target))

            tag_edges = infer_tags(nodes, set(existing_pairs), focus_ids=focus_ids)
            print(f"  Tags:       {len(tag_edges):4d} candidates")
            all_candidates.extend(tag_edges)
            for e in tag_edges:
                existing_pairs.add((e.source, e.target))

            temporal_edges = infer_temporal(nodes, set(existing_pairs))
            print(f"  Temporal:   {len(temporal_edges):4d} candidates")
            all_candidates.extend(temporal_edges)
            for e in temporal_edges:
                existing_pairs.add((e.source, e.target))

            # Stage 1: local embeddings (normal / max)
            if rmode in ("normal", "max"):
                emb_edges = infer_embeddings(nodes, set(existing_pairs), config=self.config)
                if emb_edges:
                    print(f"  Embeddings: {len(emb_edges):4d} candidates")
                    all_candidates.extend(emb_edges)
                    for e in emb_edges:
                        existing_pairs.add((e.source, e.target))

            # Stage 2: LM edge-type refinement (max only, or when llama-server is up)
            if rmode == "max":
                _nmap = {n["id"]: n for n in nodes}
                all_candidates = refine_edge_types_lm(all_candidates, nodes_by_id=_nmap)

            # Stage 3: cloud LLM on nodes that Stage 0+1+2 left unlinked
            if rmode != "quiet":
                linked_ids: set[str] = set()
                for e in all_candidates:
                    linked_ids.add(e.source)
                    linked_ids.add(e.target)
                for s, t in existing_pairs:
                    linked_ids.add(s)
                    linked_ids.add(t)
                unlinked = [n for n in nodes if n["id"] not in linked_ids]
                if focus_ids:
                    unlinked = [n for n in unlinked if n["id"] in focus_ids]
                if unlinked and provider:
                    print(f"  Stage 3 LLM: {len(unlinked)} unlinked nodes...")
                    llm_edges = infer_llm(
                        unlinked, existing_pairs, self.llm,
                        provider=provider, model=model, batch_size=batch_size,
                    )
                    print(f"  LLM:        {len(llm_edges):4d} candidates")
                    all_candidates.extend(llm_edges)

        # ── Legacy: text ─────────────────────────────────────────────────────
        elif method == "text":
            # Scores are pure functions of the pair, so a second pass can never find new edges.
            print("Running text matching (legacy)...")
            text_edges = infer_text(nodes, existing_pairs, min_score=min_score, focus_ids=focus_ids)
            print(f"  → {len(text_edges)} candidate edges")
            all_candidates.extend(text_edges)

        # ── Legacy: llm ──────────────────────────────────────────────────────
        elif method == "llm":
            print(f"Running LLM inference on all {len(nodes)} nodes...")
            llm_edges = infer_llm(
                nodes, existing_pairs, self.llm,
                provider=provider, model=model, batch_size=batch_size,
            )
            print(f"  → {len(llm_edges)} candidate edges")
            all_candidates.extend(llm_edges)

        # ── Legacy: both ─────────────────────────────────────────────────────
        elif method == "both":
            print("Running text matching...")
            text_edges = infer_text(nodes, existing_pairs, min_score=min_score, focus_ids=focus_ids)
            print(f"  → {len(text_edges)} candidate edges from text")
            all_candidates.extend(text_edges)
            for e in text_edges:
                existing_pairs.add((e.source, e.target))
                existing_pairs.add((e.target, e.source))

            text_connected: set[str] = set()
            for e in all_candidates:
                text_connected.add(e.source)
                text_connected.add(e.target)
            for s, t in existing_pairs:
                text_connected.add(s)
                text_connected.add(t)
            unlinked = [n for n in nodes if n["id"] not in text_connected]
            llm_nodes = unlinked if unlinked else nodes
            if focus_ids:
                llm_nodes = [n for n in llm_nodes if n["id"] in focus_ids]
            print(f"Running LLM inference on {len(llm_nodes)} under-connected nodes...")
            llm_edges = infer_llm(
                llm_nodes, existing_pairs, self.llm,
                provider=provider, model=model, batch_size=batch_size,
            )
            print(f"  → {len(llm_edges)} candidate edges from LLM")
            all_candidates.extend(llm_edges)

        # ── Deduplicate final candidates ─────────────────────────────────────
        seen: dict[tuple[str, str], MemoryEdge] = {}
        for e in all_candidates:
            key = (e.source, e.target)
            if key not in seen or e.confidence > seen[key].confidence:
                seen[key] = e

        uncapped_new_edges = [e for e in seen.values() if (e.source, e.target) not in committed_pairs]
        if focus_ids:
            uncapped_new_edges = [e for e in uncapped_new_edges if e.source in focus_ids or e.target in focus_ids]
        if method == "cascade" and not keep_code_links:
            nodes_by_id = {n["id"]: n for n in nodes}
            before_noise = len(uncapped_new_edges)
            uncapped_new_edges = [e for e in uncapped_new_edges if not _is_unanchored_code_link(e, nodes_by_id)]
            if before_noise != len(uncapped_new_edges):
                print(f"Skipped {before_noise - len(uncapped_new_edges)} knowledge<->code candidate(s) "
                      "without shared evidence (--keep-code-links to include).")
        uncapped_new_edges.sort(key=lambda e: (e.source, e.target, e.type))
        new_edges = _limit_edges_by_degree(uncapped_new_edges, _MAX_NEW_EDGES_PER_NODE)
        self.proposed = new_edges
        print(f"\nNew unique edges proposed: {len(new_edges)}")
        if len(new_edges) < len(uncapped_new_edges):
            print(f"Degree cap skipped {len(uncapped_new_edges) - len(new_edges)} noisy candidate(s).")

        if not new_edges:
            print("Nothing to add.")
            return 0

        if dry_run:
            print("\n[dry-run] Would add:")
            for e in sorted(new_edges, key=lambda x: -x.confidence)[:_DRY_RUN_EDGE_LIMIT]:
                print(f"  {e.source} → {e.target}  [{e.type}]  conf={e.confidence}  | {e.reason}")
            remaining = len(new_edges) - _DRY_RUN_EDGE_LIMIT
            if remaining > 0:
                print(f"  ... {remaining} more edge(s) omitted from dry-run output")
            return 0

        run_id = f"link-infer-{uuid.uuid4().hex[:12]}"
        written = self._write_edges(new_edges, committed_pairs, run_id=run_id, method=method)
        print(f"Written {written} new edges to {self.edges_path} (run_id={run_id})")
        return 0

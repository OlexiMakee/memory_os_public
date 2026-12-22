"""Algorithmic edge candidates: BM25, id structure, tags, time, embeddings, keywords. No LLM calls."""

from __future__ import annotations

import math
from memory_os.core.agents import KNOWN_AGENTS
import re
from collections import defaultdict
from datetime import datetime
from functools import cache

from memory_os.core.logger import get_logger
from memory_os.core.models import MemoryEdge

logger = get_logger(__name__)


# ---------------------------------------------------------------------------
# Stage 0 helpers — tokenizer, BM25, edge-type patterns
# ---------------------------------------------------------------------------

_STOPWORDS: set[str] = {
    "this", "that", "with", "from", "have", "will", "been", "into",
    "more", "some", "when", "what", "which", "then", "than", "also",
    "each", "they", "their", "there", "about", "after", "where",
    "other", "used", "uses", "note", "your", "object", "value",
    "these", "those", "param", "field", "list", "type", "data",
    "node", "edge", "memory", "agent",
}

_GENERIC_TAGS: set[str] = {
    "agent_comm", "task_assign", "status_report", "direct",
    *KNOWN_AGENTS, "telegram",
}

_DRY_RUN_EDGE_LIMIT = 200
_MAX_NEW_EDGES_PER_NODE = 8
_LOW_VALUE_INVENTORY_ROLES = {"systemd_service", "port", "filesystem_inventory"}


def _is_linkable_node(node: dict) -> bool:
    tags = {str(tag).lower() for tag in node.get("tags", [])}
    return (
        node.get("indexable", True)
        and node.get("domain") != "agent_comm"
        and "agent_comm" not in tags
        and not str(node.get("id", "")).startswith("comm:")
    )

def _inventory_node_role(node: dict | None) -> str:
    if not node:
        return ""
    node_id = str(node.get("id", "")).lower()
    node_type = str(node.get("type", "")).lower().replace("-", "_")
    tags = {str(tag).lower().replace("-", "_") for tag in node.get("tags", [])}

    if (
        node_id.startswith("service:systemd:")
        or node_type in {"systemd_service", "systemd_unit"}
        or {"linux_inventory", "systemd", "service"}.issubset(tags)
    ):
        return "systemd_service"
    if (
        node_id.startswith("port:")
        or node_type in {"port", "network_port"}
        or ("linux_inventory" in tags and "port" in tags)
    ):
        return "port"
    if node_id.startswith("fs:") and "linux_inventory" in tags and "filesystem" in tags:
        return "filesystem_inventory"
    return ""


def _is_low_value_inventory_cooccurrence(
    edge_type: str,
    source_node: dict | None,
    target_node: dict | None,
    reason: str,
) -> bool:
    if edge_type != "depends_on":
        return False
    if not (reason.startswith("bm25:") or reason == "text-match"):
        return False
    source_role = _inventory_node_role(source_node)
    target_role = _inventory_node_role(target_node)
    return source_role in _LOW_VALUE_INVENTORY_ROLES and target_role in _LOW_VALUE_INVENTORY_ROLES


_CODE_INVENTORY_PREFIXES = ("file:", "function:", "class:", "module:")
_EVIDENCE_LINE_SUFFIX = re.compile(r"(#.*|:\d+(-\d+)?)$")


def _is_code_inventory(node: dict) -> bool:
    return str(node.get("id", "")).startswith(_CODE_INVENTORY_PREFIXES)


def _evidence_paths(node: dict) -> set[str]:
    return {_EVIDENCE_LINE_SUFFIX.sub("", str(ev)).strip().lstrip("./") for ev in node.get("evidence") or [] if ev}


def _is_unanchored_code_link(edge: MemoryEdge, nodes_by_id: dict[str, dict]) -> bool:
    """Knowledge node <-> code inventory node with no shared evidence file: co-occurrence noise."""
    source, target = nodes_by_id.get(edge.source), nodes_by_id.get(edge.target)
    if not source or not target:
        return False
    if _is_code_inventory(source) == _is_code_inventory(target):
        return False
    return not (_evidence_paths(source) & _evidence_paths(target))


def _tokenize(text: str) -> list[str]:
    """Lowercase words ≥4 chars, minus stopwords. Shared by all Stage-0 methods."""
    words = re.findall(r"[a-zа-яіїєёa-z]{4,}", text.lower())
    return [w for w in words if w not in _STOPWORDS]


class _BM25:
    """
    Minimal BM25 implementation — no external dependencies.
    k1=1.5, b=0.75 are standard defaults (Robertson & Zaragoza 2009).
    """
    k1 = 1.5
    b   = 0.75

    def __init__(self, corpus: list[list[str]]):
        self.N = len(corpus)
        self.avgdl = sum(len(d) for d in corpus) / max(self.N, 1)
        self.df: dict[str, int] = defaultdict(int)
        self.tf: list[dict[str, int]] = []
        for doc in corpus:
            freq: dict[str, int] = defaultdict(int)
            for tok in doc:
                freq[tok] += 1
            self.tf.append(dict(freq))
            for tok in freq:
                self.df[tok] += 1
        self._idf = {tok: self._compute_idf(df) for tok, df in self.df.items()}
        self._norm = [
            self.k1 * (1 - self.b + self.b * len(doc) / self.avgdl) if self.avgdl else self.k1
            for doc in corpus
        ]

    def _compute_idf(self, df: int) -> float:
        return math.log((self.N - df + 0.5) / (df + 0.5) + 1)

    def idf(self, tok: str) -> float:
        cached = self._idf.get(tok)
        return cached if cached is not None else self._compute_idf(0)

    def score(self, doc_idx: int, query_tokens: list[str]) -> float:
        tf_d = self.tf[doc_idx]
        norm = self._norm[doc_idx]
        s = 0.0
        for tok in query_tokens:
            f = tf_d.get(tok)
            if f is None:
                continue
            s += self._idf[tok] * f * (self.k1 + 1) / (f + norm)
        return s


def _build_inverted(tokenized: list[list[str]]) -> dict[str, list[int]]:
    inv: dict[str, list[int]] = defaultdict(list)
    for i, tokens in enumerate(tokenized):
        for tok in set(tokens):
            inv[tok].append(i)
    return inv


# Patterns to infer edge type from the source node's summary.
_RE_TRIGGERS   = re.compile(r"\b(trigger|cause|initiat|launch|invok|activat|call|emit)\w*\b", re.I)
_RE_CONFIGURES = re.compile(r"\b(configur|set[s ]up|control|parameter|option|setting|tune)\w*\b", re.I)
_RE_SECURES    = re.compile(r"\b(secur|authenticat|authoriz|protect|encrypt|validat)\w*\b", re.I)
_RE_CONTAINS   = re.compile(r"\b(contain|includ|part of|consist|compris)\w*\b", re.I)


def _infer_edge_type(summary_a: str, id_a: str, id_b: str) -> str:
    """
    Best-effort edge type from source node's summary text.
    Falls back to depends_on when no pattern matches.

    "refutes" is deliberately never inferred here: RelationContractRegistry
    gates it at min_create_protocol=7 (same trust tier as supersedes/
    overrides), but _edge_protocol_level() self-assigns that level by
    construction rather than checking an external authorization -- so the
    contract enforces nothing against this heuristic. A source summary
    merely containing an everyday word like "override"/"replace"/"deprecate"
    (common in software engineering prose) was enough to auto-stale three
    previously-verified nodes purely on bm25 co-occurrence, with no actual
    contradiction between the two nodes' content. refutes requires real
    semantic judgment (LLM-assisted or human-authored patch), not regex.
    """
    # ID-hierarchy takes priority: if id_a starts with id_b → id_b contains id_a
    parts_a = re.split(r"[._\-/]", id_a)
    parts_b = re.split(r"[._\-/]", id_b)
    if len(parts_b) < len(parts_a) and parts_a[: len(parts_b)] == parts_b:
        return "contains"

    if _RE_TRIGGERS.search(summary_a):
        return "triggers"
    if _RE_CONFIGURES.search(summary_a):
        return "configures"
    if _RE_SECURES.search(summary_a):
        return "secures"
    if _RE_CONTAINS.search(summary_a):
        return "contains"
    return "depends_on"


def _edge_protocol_level(edge_type: str) -> int:
    from memory_os.core.registry import RelationContractRegistry

    contract = RelationContractRegistry().get_contract(edge_type)
    if contract is None:
        return 0
    return max(
        contract.default_protocol_level,
        contract.min_create_protocol,
        contract.min_verify_protocol,
    )


def _parse_ts(freshness: str) -> float | None:
    """Try common ISO-ish formats; return None if unparseable."""
    for fmt in ("%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(freshness[:len(fmt)], fmt).timestamp()
        except (ValueError, TypeError):
            continue
    return None


# ---------------------------------------------------------------------------
# Stage 0 — algorithmic inference
# ---------------------------------------------------------------------------

def infer_bm25(
    nodes: list[dict],
    existing_pairs: set[tuple[str, str]],
    top_k: int = 5,
    min_score: float = 1.5,
    focus_ids: set[str] | None = None,
) -> list[MemoryEdge]:
    """
    BM25 text similarity via inverted index.
    O(n·k·d) instead of O(n²) — scales to thousands of nodes without heat.

    For each node A, ranks all other nodes by BM25(their summary | A's tokens).
    Keeps the top_k candidates above min_score per node.
    """
    if len(nodes) < 2:
        return []

    tokenized = [_tokenize(n.get("summary", "")) for n in nodes]
    bm25 = _BM25(tokenized)
    inv  = _build_inverted(tokenized)
    focus_idxs = {i for i, n in enumerate(nodes) if n["id"] in focus_ids} if focus_ids else set()

    best: dict[tuple[str, str], tuple[float, MemoryEdge]] = {}

    for i, node_a in enumerate(nodes):
        # Scoped runs rank only from the focus side (the focus node's own top_k),
        # keeping cost O(k*N); a full run also adds edges where the focus node
        # lands in another node's top_k.
        if focus_idxs and i not in focus_idxs:
            continue
        qtoks = tokenized[i]
        if not qtoks:
            continue

        # Candidate indices from inverted index only (skip full O(n) scan)
        candidate_idxs: set[int] = set()
        for tok in qtoks:
            for idx in inv.get(tok, []):
                if idx != i:
                    candidate_idxs.add(idx)

        scored = [
            (bm25.score(j, qtoks), j)
            for j in candidate_idxs
        ]
        scored.sort(reverse=True)

        for score, j in scored[:top_k]:
            if score < min_score:
                break
            node_b = nodes[j]
            src, tgt = node_a["id"], node_b["id"]
            if (src, tgt) in existing_pairs or (tgt, src) in existing_pairs:
                continue
            canonical: tuple[str, str] = tuple(sorted([src, tgt]))  # type: ignore[assignment]
            if canonical in best and best[canonical][0] >= score:
                continue
            etype = _infer_edge_type(node_a.get("summary", ""), src, tgt)
            if _is_low_value_inventory_cooccurrence(etype, node_a, node_b, f"bm25:{score:.1f}"):
                continue
            edge = MemoryEdge(
                source=src,
                target=tgt,
                type=etype,
                confidence=min(round(score / 12.0, 2), 0.95),
                reason=f"bm25:{score:.1f}",
                origin="INFERRED",
            )
            best[canonical] = (score, edge)

    return [e for _, e in best.values()]


def infer_structural(
    nodes: list[dict],
    existing_pairs: set[tuple[str, str]],
    focus_ids: set[str] | None = None,
) -> list[MemoryEdge]:
    """
    ID-hierarchy edges: if B's ID segments are a strict prefix of A's ID segments,
    B contains A.  e.g.  feature.auth  →contains→  feature.auth.login
    """
    edges: list[MemoryEdge] = []
    sep = re.compile(r"[._\-/]")

    parts_map = {n["id"]: sep.split(n["id"]) for n in nodes}

    for node_a, node_b in _scored_pairs(nodes, focus_ids):
        if node_a["id"] == node_b["id"]:
            continue
        pa = parts_map[node_a["id"]]
        pb = parts_map[node_b["id"]]
        # B contains A: B's parts are a strict proper prefix of A's parts
        if len(pb) < len(pa) and pa[: len(pb)] == pb:
            src, tgt = node_b["id"], node_a["id"]
            if (src, tgt) in existing_pairs:
                continue
            edges.append(MemoryEdge(
                source=src,
                target=tgt,
                type="contains",
                confidence=1.0,
                reason="structural:id-hierarchy",
                origin="INFERRED",
            ))
            existing_pairs.add((src, tgt))

    return edges


def infer_tags(
    nodes: list[dict],
    existing_pairs: set[tuple[str, str]],
    min_shared: int = 2,
    focus_ids: set[str] | None = None,
) -> list[MemoryEdge]:
    """
    Tag co-occurrence: nodes sharing ≥min_shared tags are topically related.
    Uses co_tagged edge type (tags are already specific, so 1 shared tag is enough).
    """
    edges: list[MemoryEdge] = []
    tag_map: dict[str, set[str]] = {}
    for n in nodes:
        tags = {
            t.lower()
            for t in n.get("tags", [])
            if len(t) >= 3 and t.lower() not in _GENERIC_TAGS
        }
        tag_map[n["id"]] = tags

    seen: set[tuple[str, str]] = set()
    for i, node_a in enumerate(nodes):
        ta = tag_map[node_a["id"]]
        if not ta:
            continue
        for node_b in nodes[i + 1 :]:
            if focus_ids and node_a["id"] not in focus_ids and node_b["id"] not in focus_ids:
                continue
            tb = tag_map[node_b["id"]]
            shared = ta & tb
            if len(shared) < min_shared:
                continue
            src, tgt = node_a["id"], node_b["id"]
            canonical: tuple[str, str] = tuple(sorted([src, tgt]))  # type: ignore[assignment]
            if canonical in seen:
                continue
            if (src, tgt) in existing_pairs or (tgt, src) in existing_pairs:
                continue
            seen.add(canonical)
            edges.append(MemoryEdge(
                source=src,
                target=tgt,
                type="co_tagged",
                confidence=min(0.4 + 0.15 * len(shared), 0.9),
                reason=f"shared-tags:{','.join(sorted(shared))}",
                origin="INFERRED",
            ))

    return edges


def _limit_edges_by_degree(edges: list[MemoryEdge], max_edges_per_node: int) -> list[MemoryEdge]:
    degree: dict[str, int] = defaultdict(int)
    selected: list[MemoryEdge] = []
    for edge in sorted(edges, key=lambda item: item.confidence, reverse=True):
        if degree[edge.source] >= max_edges_per_node or degree[edge.target] >= max_edges_per_node:
            continue
        selected.append(edge)
        degree[edge.source] += 1
        degree[edge.target] += 1
    return selected


def infer_temporal(
    nodes: list[dict],
    existing_pairs: set[tuple[str, str]],
    window_hours: float = 48.0,
    min_bm25: float = 0.5,
) -> list[MemoryEdge]:
    """
    Temporal proximity: nodes created within window_hours that also share
    BM25 similarity above min_bm25 are likely co_created.
    The BM25 guard prevents spurious edges between unrelated contemporaneous nodes.
    """
    window_secs = window_hours * 3600

    # Only process nodes with parseable timestamps
    timed: list[tuple[float, dict]] = []
    for n in nodes:
        ts = _parse_ts(n.get("freshness", ""))
        if ts is not None:
            timed.append((ts, n))

    if len(timed) < 2:
        return []

    timed.sort(key=lambda x: x[0])

    # Build a small BM25 index for just the timed nodes
    timed_nodes = [n for _, n in timed]
    tokenized   = [_tokenize(n.get("summary", "")) for n in timed_nodes]
    bm25        = _BM25(tokenized)

    edges: list[MemoryEdge] = []
    seen: set[tuple[str, str]] = set()

    for i, (ts_a, node_a) in enumerate(timed):
        for j in range(i + 1, len(timed)):
            ts_b, node_b = timed[j]
            if ts_b - ts_a > window_secs:
                break  # sorted by time — no need to look further
            src, tgt = node_a["id"], node_b["id"]
            canonical: tuple[str, str] = tuple(sorted([src, tgt]))  # type: ignore[assignment]
            if canonical in seen:
                continue
            if (src, tgt) in existing_pairs or (tgt, src) in existing_pairs:
                continue
            # BM25 guard: require some topical overlap
            score = bm25.score(j, tokenized[i])
            if score < min_bm25:
                continue
            seen.add(canonical)
            edges.append(MemoryEdge(
                source=src,
                target=tgt,
                type="co_created",
                confidence=min(round(score / 8.0, 2), 0.7),
                reason=f"temporal:{abs(ts_b - ts_a) / 3600:.1f}h apart",
                origin="INFERRED",
            ))

    return edges


# ---------------------------------------------------------------------------
# Stage 1 stub — local embedding model (M4 Neural Engine / RTX 3060 Ti CUDA)
# ---------------------------------------------------------------------------

def infer_embeddings(
    nodes: list[dict],
    existing_pairs: set[tuple[str, str]],
    config=None,
    top_k: int = 5,
    min_cosine: float = 0.75,
) -> list[MemoryEdge]:
    """
    Stage 1: local embedding similarity via Ollama nomic-embed-text.

    M4:         ~15ms/node via Metal, 22MB model, cached after first run
    RTX 3060Ti: FAISS CUDA path (future — add faiss-gpu to deps)

    Requires: ollama pull nomic-embed-text
    Returns [] if Ollama is unavailable or not yet configured.
    """
    try:
        from memory_os.modules.embedding_provider import EmbeddingProvider
        from memory_os.core.resource_guard import ResourceGuard
        guard    = ResourceGuard(config=config)
        provider = EmbeddingProvider(config=config, guard=guard)
        return provider.infer_edges(nodes, existing_pairs, top_k=top_k, min_cosine=min_cosine)
    except Exception as exc:
        logger.info(f"[LinkInferrer] Stage 1 embeddings unavailable: {exc}")
        return []


# ---------------------------------------------------------------------------
# Legacy text-matching (kept for --method text backward compatibility)
# ---------------------------------------------------------------------------

@cache
def _id_keywords(node_id: str) -> frozenset[str]:
    parts = re.split(r"[._\-/]", node_id.lower())
    skip = {
        "notion", "page", "home", "entry", "database", "status", "verified", "fact",
        "book", "books", "film", "films", "game", "games", "idea", "ideas",
        "plan", "wiki", "team", "demo", "refs", "tbd", "real", "base",
        "core", "info", "data", "list", "item", "type", "work", "note",
        "tips", "docs", "tech", "prod", "mark",
    }
    return frozenset(p for p in parts if len(p) >= 5 and p not in skip)


_KEYWORD_PATTERNS: dict[str, re.Pattern[str]] = {}


def _keyword_pattern(kw: str) -> re.Pattern[str]:
    # Explicit cache: graphs have thousands of keywords, far past re's internal 512-entry cache.
    pattern = _KEYWORD_PATTERNS.get(kw)
    if pattern is None:
        pattern = _KEYWORD_PATTERNS[kw] = re.compile(rf"\b{re.escape(kw)}\b")
    return pattern


def _text_score(node_a: dict, node_b: dict) -> float:
    id_kw_b = _id_keywords(node_b["id"])
    if not id_kw_b:
        return 0.0
    summary_a = node_a["summary"].lower()
    hits = sum(1 for kw in id_kw_b if _keyword_pattern(kw).search(summary_a))
    return hits / len(id_kw_b)


def _scored_pairs(nodes: list[dict], focus_ids: set[str] | None):
    if not focus_ids:
        for a in nodes:
            for b in nodes:
                yield a, b
        return
    for a in nodes:
        if a["id"] in focus_ids:
            for b in nodes:
                yield a, b
        else:
            for b in nodes:
                if b["id"] in focus_ids:
                    yield a, b


def infer_text(
    nodes: list[dict],
    existing_pairs: set[tuple[str, str]],
    min_score: float = 0.3,
    focus_ids: set[str] | None = None,
) -> list[MemoryEdge]:
    """Legacy text/ID keyword matching. Kept for --method text compatibility.

    With focus_ids only pairs touching those nodes are scored: O(k*N).
    """
    candidates: list[MemoryEdge] = []
    for a, b in _scored_pairs(nodes, focus_ids):
        if a["id"] == b["id"] or (a["id"], b["id"]) in existing_pairs:
            continue
        score = _text_score(a, b)
        if score < min_score:
            continue
        if _is_low_value_inventory_cooccurrence("depends_on", a, b, "text-match"):
            continue
        candidates.append(MemoryEdge(
            source=a["id"],
            target=b["id"],
            type="depends_on",
            confidence=round(score, 2),
            reason="text-match",
            origin="INFERRED",
        ))
    seen: dict[tuple[str, str], MemoryEdge] = {}
    for e in candidates:
        key = tuple(sorted([e.source, e.target]))
        if key not in seen or e.confidence > seen[key].confidence:
            seen[key] = e
    return list(seen.values())

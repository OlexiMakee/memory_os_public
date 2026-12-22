"""Edge typing and edge discovery through a local or cloud LLM."""

from __future__ import annotations

import json
import re
from typing import Any

from memory_os.core.interfaces import ILlmProviderService
from memory_os.core.logger import get_logger
from memory_os.core.models import MemoryEdge

logger = get_logger(__name__)


# ---------------------------------------------------------------------------
# LLM system prompt (Stage 3 — unchanged)
# ---------------------------------------------------------------------------

LINK_INFER_SYSTEM_PROMPT = """\
You are a knowledge graph edge inferrer for Memory OS.

You receive a list of memory nodes (id + summary). Your task is to find \
meaningful relationships between them and output edges.

Edge types available:
- depends_on   : A needs B to be understood / function
- triggers     : A causes or initiates B
- configures   : A sets up parameters/behaviour of B
- contains     : A is a parent/container of B
- refutes      : A contradicts or supersedes B

Rules:
1. Only output edges where the relationship is CLEAR and NON-TRIVIAL.
2. Do NOT output edges that already exist (provided in EXISTING EDGES).
3. Prefer specificity — if A mentions B by name or concept, that is a strong signal.
4. Output ONLY a raw JSON array of edge objects. No markdown, no explanation.

Schema:
[
  {"source": "node_id", "target": "node_id", "type": "edge_type", "reason": "one sentence why"}
]
"""


# ---------------------------------------------------------------------------
# Stage 2 stub — local LM for edge-type refinement
# ---------------------------------------------------------------------------

def refine_edge_types_lm(
    edges: list[MemoryEdge],
    nodes_by_id: dict[str, dict] | None = None,
) -> list[MemoryEdge]:
    """Stage 2: reclassify generic depends_on edges using llama-server constrained decoding.

    Uses the action llama-server (LLAMA_SERVER_URL) with a JSON schema constraint
    so the model outputs a valid edge type directly — no parsing errors, ~30 tokens/edge.

    Falls back to returning edges unchanged when:
    - LLAMA_SERVER_URL is not set or server is unreachable
    - The server returns an error for any individual edge (that edge keeps depends_on)

    Only processes edges with type == "depends_on" to avoid reclassifying edges
    that already have a specific type from Stage 0.
    """
    import json as _json

    try:
        from memory_os.core.llm_service import _discover_llama_server, _call_llama_server
    except ImportError:
        return edges

    url = _discover_llama_server()
    if not url:
        return edges

    _EDGE_TYPE_SCHEMA: dict[str, Any] = {
        "type": "object",
        "properties": {
            "type": {
                "type": "string",
                "enum": [
                    "depends_on", "triggers", "configures", "contains",
                    "refutes", "secures", "reads_from", "writes_to",
                ],
            }
        },
        "required": ["type"],
    }

    refined: list[MemoryEdge] = []
    for edge in edges:
        if edge.type != "depends_on":
            refined.append(edge)
            continue

        src_summary = (nodes_by_id or {}).get(edge.source, {}).get("summary", edge.source)[:120]
        tgt_summary = (nodes_by_id or {}).get(edge.target, {}).get("summary", edge.target)[:120]
        prompt = (
            f'Source: "{src_summary}"\n'
            f'Target: "{tgt_summary}"\n'
            f'Link reason: {edge.reason}\n'
            'Classify the directed relationship from Source to Target. Output JSON only.'
        )
        try:
            raw = _call_llama_server(url, prompt, _EDGE_TYPE_SCHEMA, max_tokens=30).text
            import re as _re
            raw = _re.sub(r'.*?</think>\s*', '', raw, flags=_re.DOTALL).strip()
            result = _json.loads(raw)
            new_type = result.get("type", "depends_on")
            if new_type and new_type != edge.type:
                edge = MemoryEdge(
                    source=edge.source,
                    target=edge.target,
                    type=new_type,
                    domain=edge.domain,
                    confidence=edge.confidence,
                    evidence=edge.evidence,
                    reason=f"{edge.reason}|stage2:{new_type}",
                    origin=edge.origin or "INFERRED",
                )
        except Exception as _e:
            import sys as _sys
            print(f'Ignored exception: {_e}', file=_sys.stderr)  # keep original edge on any error
        refined.append(edge)

    logger.info(f"[LinkInferrer] Stage 2 refined {len([e for e in refined if 'stage2' in e.reason])} edges.")
    return refined


# ---------------------------------------------------------------------------
# Stage 3 — Cloud LLM batch inference (unchanged)
# ---------------------------------------------------------------------------

def infer_llm(
    nodes: list[dict],
    existing_pairs: set[tuple[str, str]],
    llm: ILlmProviderService,
    provider: str | None = None,
    model: str | None = None,
    batch_size: int = 60,
) -> list[MemoryEdge]:
    """Return candidate edges via LLM semantic analysis."""
    all_edges: list[MemoryEdge] = []

    def _node_line(n: dict) -> str:
        summary = n["summary"][:200].replace("\n", " ")
        return f'{n["id"]}: {summary}'

    existing_lines = [f"{s} -> {t}" for s, t in sorted(existing_pairs)[:200]]

    for i in range(0, len(nodes), batch_size):
        batch = nodes[i : i + batch_size]
        node_block = "\n".join(_node_line(n) for n in batch)
        all_ids    = "\n".join(n["id"] for n in nodes)

        user_message = (
            f"ALL NODE IDs (for reference):\n{all_ids}\n\n"
            f"NODES TO ANALYSE (batch {i // batch_size + 1}):\n{node_block}\n\n"
            f"EXISTING EDGES (do not repeat):\n" + "\n".join(existing_lines[:100])
        )

        logger.info(f"[LinkInferrer] LLM batch {i // batch_size + 1}: {len(batch)} nodes")

        try:
            raw = llm.call_llm(
                user_message=user_message,
                system_prompt=LINK_INFER_SYSTEM_PROMPT,
                provider=provider,
                model=model,
                prompt_name="link-infer",
            )
            raw = raw.strip()
            if raw.startswith("```"):
                raw = re.sub(r"^```[a-z]*\n?", "", raw)
                raw = re.sub(r"\n?```$", "", raw)

            proposals = json.loads(raw)
            if not isinstance(proposals, list):
                logger.warning("[LinkInferrer] LLM returned non-list, skipping batch")
                continue

            # Collect valid node IDs for phantom-edge guard
            valid_ids = {n["id"] for n in nodes}

            for p in proposals:
                src   = p.get("source", "")
                tgt   = p.get("target", "")
                etype = p.get("type", "depends_on")
                reason = p.get("reason", "llm-infer")

                if not src or not tgt or src == tgt:
                    continue
                # Guard: skip edges referencing non-existent nodes
                if src not in valid_ids or tgt not in valid_ids:
                    logger.warning(f"[LinkInferrer] LLM proposed phantom edge {src}→{tgt}, skipping.")
                    continue
                if (src, tgt) in existing_pairs:
                    continue

                all_edges.append(MemoryEdge(
                    source=src,
                    target=tgt,
                    type=etype,
                    confidence=0.8,
                    reason=reason,
                    origin="INFERRED",
                ))

        except (json.JSONDecodeError, KeyError) as exc:
            logger.error(f"[LinkInferrer] Failed to parse LLM response: {exc}")
        except RuntimeError as exc:
            logger.error(f"[LinkInferrer] LLM call failed: {exc}")
            raise

    return all_edges

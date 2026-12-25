"""Argument definitions for the commands in memory_cmds.py."""

import argparse
from typing import Any

from memory_os.cli_groups.memory_cmds import (
    cmd_backlinks,
    cmd_change_size,
    cmd_compact,
    cmd_compress,
    cmd_db_optimize,
    cmd_graph_map,
    cmd_ingest_transcript,
    cmd_link_infer,
    cmd_memory_browse,
    cmd_memory_curate,
    cmd_memory_dedup_candidates,
    cmd_memory_health,
    cmd_memory_log,
    cmd_memory_merge_apply,
    cmd_memory_merge_preview,
    cmd_memory_revert,
    cmd_memory_show,
    cmd_memory_write,
    cmd_prune,
    cmd_query,
    cmd_rag,
    cmd_search,
    cmd_snapshot,
    cmd_stats,
    cmd_sync,
    cmd_transition,
    cmd_unlinked,
)


def register_memory_parsers(subparsers: Any) -> None:
    snapshot_parser = subparsers.add_parser("snapshot", help="Build compact memory snapshot for this repo.")
    snapshot_parser.add_argument("--write", action="store_true", help="Write agent_context/memory_snapshot.json")
    snapshot_parser.set_defaults(func=cmd_snapshot)

    change_size_parser = subparsers.add_parser(
        "change-size",
        help="Advisory small-batch warnings for the current uncommitted change set.",
    )
    change_size_parser.add_argument("--format", choices={"json", "text"}, default="text")
    change_size_parser.set_defaults(func=cmd_change_size)

    compact_parser = subparsers.add_parser(
        "compact",
        help="Parse task capsules to extract new memory nodes and edges via LLM.",
    )
    compact_parser.add_argument("--provider", help="Optional provider override (ollama, gemini, groq, openrouter, openai). Default: local Ollama first, then free cloud tiers.")
    compact_parser.add_argument("--model", help="Optional model override")
    compact_parser.add_argument("--json", action="store_true", help="Output the result as JSON; progress goes to stderr.")
    compact_parser.set_defaults(func=cmd_compact)

    sync_parser = subparsers.add_parser(
        "sync",
        help="Sync JSONL memory nodes and edges to the SQLite index. Exits with 1 if the database has rows the files lack.",
    )
    sync_parser.add_argument(
        "--delete-db-only", action="store_true",
        help="Delete nodes and edges that exist only in the database. Without it they are kept and listed.",
    )
    sync_parser.add_argument("--json", action="store_true", help="Output result as JSON.")
    sync_parser.set_defaults(func=cmd_sync)

    compress_parser = subparsers.add_parser(
        "compress",
        help="Use LLM to semantically merge verified memory nodes.",
    )
    compress_parser.add_argument("--provider", help="Optional provider override (ollama, gemini, groq, openrouter, openai). Default: local Ollama first, then free cloud tiers.")
    compress_parser.add_argument("--model", help="Optional model override")
    compress_parser.add_argument("--dry-run", action="store_true", help="Show what would be merged without writing.")
    compress_parser.add_argument("--json", action="store_true", help="Output the result as JSON; progress goes to stderr.")
    compress_parser.set_defaults(func=cmd_compress)

    link_infer_parser = subparsers.add_parser(
        "link-infer",
        help="Automatically discover and add edges between memory nodes.",
    )
    link_infer_parser.add_argument(
        "--method",
        choices=["cascade", "text", "llm", "both"],
        default="cascade",
        help="Edge discovery method: cascade (default — BM25+structural+tags+temporal then LLM on unlinked), text, llm, both.",
    )
    link_infer_parser.add_argument(
        "--resource-mode",
        choices=["quiet", "normal", "max"],
        default=None,
        dest="resource_mode",
        help="Resource budget: quiet (Stage 0 only), normal (+ embeddings when available), max (+ local LM). Defaults to config value.",
    )
    link_infer_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print proposed edges without writing to edges.jsonl.",
    )
    link_infer_parser.add_argument(
        "--min-score",
        type=float,
        default=0.3,
        help="Minimum confidence score for text-matching method (0.0–1.0, default 0.3).",
    )
    link_infer_parser.add_argument(
        "--provider",
        default=None,
        help="LLM provider override (ollama, gemini, groq, openrouter, openai). Default: local Ollama first, then free cloud tiers.",
    )
    link_infer_parser.add_argument(
        "--model",
        default=None,
        help="LLM model override.",
    )
    link_infer_parser.add_argument(
        "--batch-size",
        type=int,
        default=60,
        help="Number of nodes per LLM batch (default 60).",
    )
    link_infer_parser.add_argument(
        "--exclude-types",
        default="",
        help="Comma-separated node types to skip during edge discovery (e.g. 'chat_history,draft').",
    )
    link_infer_parser.add_argument(
        "--node",
        action="append",
        default=[],
        dest="nodes",
        metavar="NODE_ID",
        help="Repeatable. Only propose edges incident to these node ids (O(k*N) for --method text).",
    )
    link_infer_parser.add_argument(
        "--keep-code-links",
        action="store_true",
        help="Cascade: keep knowledge<->code-inventory (file:/function:/class:/module:) candidates that share no evidence file.",
    )
    link_infer_parser.add_argument("--json", action="store_true", help="Output the result as JSON; progress goes to stderr.")
    link_infer_parser.set_defaults(func=cmd_link_infer)

    prune_parser = subparsers.add_parser(
        "prune",
        help="Archive stale and superseded memory nodes and edges.",
    )
    prune_parser.add_argument("--json", action="store_true", help="Output the result as JSON; progress goes to stderr.")
    prune_parser.set_defaults(func=cmd_prune)

    transition_parser = subparsers.add_parser(
        "transition",
        help="Promote observed nodes to verified; handle overrides/refutes deprecation; write manifest.",
    )
    transition_parser.add_argument("--prune", action="store_true", help="Also archive stale/superseded nodes after transition.")
    transition_parser.add_argument("--validator", default="cli_transition", help="Validator name recorded in events.jsonl.")
    transition_parser.add_argument("--min-confidence", type=float, default=None, help="Minimum confidence required to promote draft/observed nodes. Defaults to config confidence_threshold (0.7).")
    transition_parser.add_argument("--json", action="store_true", help="Output result as JSON.")
    transition_parser.set_defaults(func=cmd_transition)

    graph_map_parser = subparsers.add_parser("graph-map", help="Generate codebase graph map or visual HTML graph visualization.")
    graph_map_parser.add_argument("--emit-nodes", action="store_true")
    graph_map_parser.add_argument("--format", choices={"json", "text"}, default="text")
    graph_map_parser.add_argument("--visual", action="store_true", help="Generate interactive HTML visualization of the memory graph.")
    graph_map_parser.add_argument("--html", type=str, default=None, help="Output path for the generated HTML visualization.")
    graph_map_parser.set_defaults(func=cmd_graph_map)

    search_parser = subparsers.add_parser(
        "search",
        help="Query memory runtime nodes, codebase symbols, and traverse relations."
    )
    search_parser.add_argument("query", help="Keyword query or exact symbol.")
    search_parser.add_argument("--depth", type=int, default=1, help="Retrieval traversal recursion depth.")
    search_parser.add_argument("--json", action="store_true", help="Output raw JSON instead of human-readable text.")
    search_parser.add_argument("--semantic", action="store_true", help="Force semantic vector search instead of lexical/keyword search.")
    search_parser.add_argument("--hybrid", action="store_true", help="Reciprocal Rank Fusion (RRF) combining lexical FTS5 and semantic vectors.")
    search_parser.add_argument("--all-time", action="store_true", help="Include temporally expired facts (valid_until in past).")
    search_parser.add_argument("--include-superseded", action="store_true", help="Include superseded and archived nodes in search results.")
    search_parser.set_defaults(func=cmd_search)

    stats_parser = subparsers.add_parser("stats", help=argparse.SUPPRESS)
    stats_parser.add_argument("--json", action="store_true", help="Output raw JSON instead of human-readable YAML.")
    stats_parser.add_argument("--run-id", dest="run_id", help="Only LLM calls made by this run.")
    stats_parser.set_defaults(func=cmd_stats)

    rag_parser = subparsers.add_parser("rag", help=argparse.SUPPRESS)
    rag_parser.add_argument("query")
    rag_parser.add_argument("--json", action="store_true", help="Output the result as JSON; progress goes to stderr.")
    rag_parser.set_defaults(func=cmd_rag)

    ingest_parser = subparsers.add_parser("ingest-transcript", help=argparse.SUPPRESS)
    ingest_parser.add_argument("log_file")
    ingest_parser.add_argument("--provider", default="gemini")
    ingest_parser.add_argument("--model", default="")
    ingest_parser.add_argument("--json", action="store_true", help="Output the result as JSON; progress goes to stderr.")
    ingest_parser.set_defaults(func=cmd_ingest_transcript)

    db_optimize_parser = subparsers.add_parser("db-optimize", help=argparse.SUPPRESS)
    db_optimize_parser.add_argument("--json", action="store_true", help="Output the result as JSON; progress goes to stderr.")
    db_optimize_parser.set_defaults(func=cmd_db_optimize)

    query_parser = subparsers.add_parser(
        "query",
        help="Filter memory nodes by metadata (type, trust, status, tag, date).",
    )
    query_parser.add_argument("--type", help="Filter by node type (rule, fact, policy, …)")
    query_parser.add_argument("--trust", help="Filter by trust level (verified, unverified, extracted, inferred)")
    query_parser.add_argument("--status", help="Filter by status (draft, observed, verified, stale, superseded)")
    query_parser.add_argument("--tag", help="Filter by tag (exact match, case-insensitive)")
    query_parser.add_argument("--since", help="Filter nodes with freshness >= ISO date (e.g. 2026-06-01)")
    query_parser.add_argument("--limit", type=int, default=None, help="Maximum nodes to return (default: all).")
    query_parser.add_argument("--offset", type=int, default=0, help="Skip the first N matching nodes.")
    query_parser.add_argument("--json", action="store_true", help="Output raw JSON.")
    query_parser.set_defaults(func=cmd_query)

    backlinks_parser = subparsers.add_parser(
        "backlinks",
        help="Show all nodes that reference a given node ID via edges, related_nodes, or text.",
    )
    backlinks_parser.add_argument("node_id", help="Target node ID to look up.")
    backlinks_parser.add_argument("--json", action="store_true", help="Output raw JSON.")
    backlinks_parser.set_defaults(func=cmd_backlinks)

    memory_history_parser = subparsers.add_parser(
        "memory",
        help="Memory history and maintenance — log/show/revert/health/curate/merge for the memory runtime.",
    )
    memory_history_subparsers = memory_history_parser.add_subparsers(dest="memory_action", required=True)

    memory_write_parser = memory_history_subparsers.add_parser("write", help="Record a memory node (agent decision/fact/failed_attempt) as a draft candidate through the lifecycle gate.")
    memory_write_parser.add_argument("--type", dest="node_type", default="fact", choices=["fact", "rule", "config", "policy", "failed_attempt"], help="Node type (default fact).")
    memory_write_parser.add_argument("--summary", required=True, help="The fact/decision text.")
    memory_write_parser.add_argument("--id", dest="node_id", default=None, help="Node id; auto-generated from summary when omitted.")
    memory_write_parser.add_argument("--evidence", nargs="*", default=[], help="Evidence files/URLs (space- or comma-separated).")
    memory_write_parser.add_argument("--tags", default=None, help="Comma-separated tags.")
    memory_write_parser.add_argument("--confidence", type=float, default=0.8, help="Candidate confidence 0..1 (default 0.8).")
    memory_write_parser.add_argument("--validator", default=None, help="Recorded validator id (defaults to MEMORY_OS_AGENT_ID).")
    memory_write_parser.add_argument("--supersedes", action="append", default=[], help="Repeatable. Node ID(s) marked superseded by this node.")
    memory_write_parser.add_argument("--allow-non-ascii", action="store_true", help="Allow non-ASCII alphabetic text even under en-strict language_policy.")
    memory_write_parser.add_argument("--relates-to", dest="relates_to", action="append", default=[], metavar="ID[:TYPE]", help="Repeatable. Explicit edge new-node -> ID (TYPE defaults to depends_on). Validated before the node is written.")
    memory_write_parser.add_argument("--protocol", type=int, default=None, help="Protocol level for --relates-to edges (default: relation's deterministic level).")
    memory_write_parser.add_argument("--json", action="store_true", help="Output result as JSON.")
    memory_write_parser.set_defaults(func=cmd_memory_write)

    memory_log_parser = memory_history_subparsers.add_parser("log", help="Chronological event history, optionally scoped to one node.")
    memory_log_parser.add_argument("--node", default=None, help="Limit to events for this node ID.")
    memory_log_parser.add_argument("--limit", type=int, default=None, help="Show only the most recent N events.")
    memory_log_parser.add_argument("--format", choices={"json", "text"}, default="text")
    memory_log_parser.set_defaults(func=cmd_memory_log)

    memory_show_parser = memory_history_subparsers.add_parser("show", help="One node's current/archived state plus its full event history.")
    memory_show_parser.add_argument("node_id", help="Node ID to look up.")
    memory_show_parser.add_argument("--format", choices={"json", "text"}, default="text")
    memory_show_parser.set_defaults(func=cmd_memory_show)

    memory_revert_parser = memory_history_subparsers.add_parser("revert", help="Restore an archived (pruned/superseded) node back as a draft. Does not restore its old edges.")
    memory_revert_parser.add_argument("node_id", help="Node ID to restore from archived_nodes.jsonl.")
    memory_revert_parser.add_argument("--dry-run", action="store_true")
    memory_revert_parser.add_argument("--format", choices={"json", "text"}, default="text")
    memory_revert_parser.set_defaults(func=cmd_memory_revert)

    memory_health_parser = memory_history_subparsers.add_parser(
        "health",
        help="Graph health summary: live/archived nodes, edge density, orphan rate, comm noise, and eval readiness.",
    )
    memory_health_parser.add_argument("--format", choices={"json", "text"}, default="text")
    memory_health_parser.set_defaults(func=cmd_memory_health)

    memory_curate_parser = memory_history_subparsers.add_parser(
        "curate",
        help="Actionable curation queue: merge candidates, connected components, and orphan nodes.",
    )
    memory_curate_parser.add_argument("--format", choices={"json", "text"}, default="text")
    memory_curate_parser.add_argument("--limit", type=int, default=10, help="Limit merge candidates and components in the report.")
    memory_curate_parser.set_defaults(func=cmd_memory_curate)

    memory_dedup_candidates_parser = memory_history_subparsers.add_parser(
        "dedup-candidates",
        help="Deterministic candidate nodes for deduplication based on embedding cosine similarity >= 0.9 or Jaccard similarity >= 0.8.",
    )
    memory_dedup_candidates_parser.add_argument("--format", choices={"json", "text"}, default="text")
    memory_dedup_candidates_parser.add_argument("--limit", type=int, default=None, help="Limit the number of candidates.")
    memory_dedup_candidates_parser.set_defaults(func=cmd_memory_dedup_candidates)

    memory_merge_preview_parser = memory_history_subparsers.add_parser(
        "merge-preview",
        help="Preview semantic merge groups with canonical node choice and replacement plan.",
    )
    memory_merge_preview_parser.add_argument("--format", choices={"json", "text"}, default="text")
    memory_merge_preview_parser.add_argument("--limit", type=int, default=10, help="Limit merge groups in the report.")
    memory_merge_preview_parser.set_defaults(func=cmd_memory_merge_preview)

    memory_merge_apply_parser = memory_history_subparsers.add_parser(
        "merge-apply",
        help="Apply semantic merge groups through patch-backed memory rewrites.",
    )
    memory_merge_apply_parser.add_argument("--format", choices={"json", "text"}, default="text")
    memory_merge_apply_parser.add_argument("--limit", type=int, default=10, help="Limit merge groups to apply.")
    memory_merge_apply_parser.add_argument("--dry-run", action="store_true", help="Preview the patch-backed merge without writing.")
    memory_merge_apply_parser.set_defaults(func=cmd_memory_merge_apply)

    memory_browse_parser = memory_history_subparsers.add_parser(
        "browse",
        help="Focus a node or query and show its local memory neighborhood.",
    )
    memory_browse_parser.add_argument("query", nargs="?", default="", help="Node ID or search query.")
    memory_browse_parser.add_argument("--node-id", dest="node_id", default=None, help="Explicit node ID to focus.")
    memory_browse_parser.add_argument("--depth", type=int, default=1, help="Search depth when resolving the focus query.")
    memory_browse_parser.add_argument("--limit", type=int, default=3, help="Max focus nodes to show.")
    memory_browse_parser.add_argument("--neighbors", type=int, default=8, help="Max nearby nodes to show per focus node.")
    memory_browse_parser.add_argument("--edges", type=int, default=12, help="Max inbound/outbound edges to show per focus node.")
    memory_browse_parser.add_argument("--format", choices={"json", "text"}, default="text")
    memory_browse_parser.set_defaults(func=cmd_memory_browse)

    unlinked_parser = subparsers.add_parser("unlinked", help=argparse.SUPPRESS)
    unlinked_parser.add_argument("--json", action="store_true")
    unlinked_parser.set_defaults(func=cmd_unlinked)

"""Argument definitions for the commands in graph_cmds.py."""

from typing import Any

from memory_os.cli_groups.graph_cmds import (
    cmd_edge,
    cmd_graph,
    cmd_warn,
)


def register_graph_parsers(subparsers: Any) -> None:
    edge_parser = subparsers.add_parser("edge", help="Deterministic, patch-backed edge add/remove.")
    edge_subparsers = edge_parser.add_subparsers(dest="edge_action", required=True)
    edge_add_parser = edge_subparsers.add_parser("add", help="Add one explicit edge (no scoring).")
    edge_add_parser.add_argument("source", help="Source node ID.")
    edge_add_parser.add_argument("target", help="Target node ID.")
    edge_add_parser.add_argument("--type", dest="edge_type", default="depends_on", help="Relation type (default depends_on).")
    edge_add_parser.add_argument("--reason", default="explicit", help="Recorded reason (default 'explicit').")
    edge_add_parser.add_argument("--evidence", nargs="*", default=[], help="Evidence files/URLs.")
    edge_add_parser.add_argument("--confidence", type=float, default=1.0)
    edge_add_parser.add_argument("--protocol", type=int, default=None, help="Protocol level (default: relation's deterministic level).")
    edge_add_parser.add_argument("--dry-run", action="store_true")
    edge_add_parser.add_argument("--format", choices={"json", "text"}, default="text")
    edge_add_parser.set_defaults(func=cmd_edge)
    edge_remove_parser = edge_subparsers.add_parser("remove", help="Remove edges by key, --reason and/or --run-id (selectors are ANDed).")
    edge_remove_parser.add_argument("source", nargs="?", default=None, help="Source node ID (with target and --type).")
    edge_remove_parser.add_argument("target", nargs="?", default=None, help="Target node ID.")
    edge_remove_parser.add_argument("--type", dest="edge_type", default=None, help="Relation type; required with source/target.")
    edge_remove_parser.add_argument("--reason", default=None, help="Exact edge reason, e.g. 'text-match'.")
    edge_remove_parser.add_argument("--run-id", dest="run_id", default=None, help="Edges written by this link-infer / edge add run.")
    edge_remove_parser.add_argument("--dry-run", action="store_true")
    edge_remove_parser.add_argument("--format", choices={"json", "text"}, default="text")
    edge_remove_parser.set_defaults(func=cmd_edge)

    graph_parser = subparsers.add_parser("graph", help="Query the memory graph (explain, path, report).")
    graph_subparsers = graph_parser.add_subparsers(dest="graph_action", required=True)

    graph_explain_parser = graph_subparsers.add_parser("explain", help="Explain a node, its neighbors, degree, and warnings.")
    graph_explain_parser.add_argument("query", help="Exact node ID or case-insensitive symbol/substring.")
    graph_explain_parser.add_argument("--json", action="store_true", help="Output raw JSON.")
    graph_explain_parser.set_defaults(func=cmd_graph)

    graph_path_parser = graph_subparsers.add_parser("path", help="Find shortest BFS path between two nodes.")
    graph_path_parser.add_argument("source", help="Source node ID or query.")
    graph_path_parser.add_argument("target", help="Target node ID or query.")
    graph_path_parser.add_argument("--max-depth", dest="max_depth", type=int, default=8, help="Maximum BFS hops (default 8).")
    graph_path_parser.add_argument("--directed", action="store_true", help="Follow directed edge orientation only.")
    graph_path_parser.add_argument("--json", action="store_true", help="Output raw JSON.")
    graph_path_parser.set_defaults(func=cmd_graph)

    graph_dedupe_parser = graph_subparsers.add_parser("dedupe", help="Collapse duplicate node ids / edge keys (e.g. after a merge=union git merge). Patch-backed.")
    graph_dedupe_parser.add_argument("--dry-run", action="store_true")
    graph_dedupe_parser.add_argument("--json", action="store_true", help="Output raw JSON.")
    graph_dedupe_parser.set_defaults(func=cmd_graph)

    graph_report_parser = graph_subparsers.add_parser("report", help="Summarize graph size, edge origins, god nodes, and clusters.")
    graph_report_parser.add_argument("--top-n", dest="top_n", type=int, default=10, help="Number of god nodes to include (default 10).")
    graph_report_parser.add_argument("--json", action="store_true", help="Output raw JSON.")
    graph_report_parser.set_defaults(func=cmd_graph)

    warn_parser = subparsers.add_parser("warn", help="Check active failed_attempt warnings for target files or query.")
    warn_parser.add_argument("--files", nargs="*", default=[], help="Target file paths (space- or comma-separated).")
    warn_parser.add_argument("--query", default="", help="Optional keyword query.")
    warn_parser.add_argument("--json", action="store_true", help="Output raw JSON.")
    warn_parser.set_defaults(func=cmd_warn)

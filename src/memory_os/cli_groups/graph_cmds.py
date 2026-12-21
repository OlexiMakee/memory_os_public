"""CLI handlers for `memory_os graph` and `memory_os warn`."""

from __future__ import annotations

import argparse
import json
import sys

from memory_os.core.config import MemoryOSConfig
from memory_os.modules.search import MemorySearcher
from memory_os.toolkit.graph_query import explain_node, graph_report, shortest_path


def _is_json(args: argparse.Namespace) -> bool:
    return bool(getattr(args, "json", False)) or getattr(args, "format", "text") == "json"


def _print_explain_text(result: dict) -> None:
    node = result["node"]
    print(f"[{node['id']}] ({node.get('type', '?')})  degree={result['degree']} (in={result['in_degree']}, out={result['out_degree']})")
    print(f"  Summary : {node.get('summary', '')}")
    if node.get("evidence"):
        print(f"  Evidence: {', '.join(node['evidence'])}")
    if result["incoming_edges"]:
        print(f"  Incoming ({len(result['incoming_edges'])}):")
        for e in result["incoming_edges"]:
            print(f"    <- {e['source']} --{e['relation']}--> [{e['origin']}]")
    if result["outgoing_edges"]:
        print(f"  Outgoing ({len(result['outgoing_edges'])}):")
        for e in result["outgoing_edges"]:
            print(f"    -> --{e['relation']}--> {e['target']} [{e['origin']}]")
    if result["warnings"]:
        print(f"  Warnings ({len(result['warnings'])}):")
        for w in result["warnings"]:
            print(f"    [!] {w['id']}: {w['summary']}")


def _print_path_text(result: dict) -> None:
    print(f"Path ({result['hops']} hop(s)): {result['source']} -> {result['target']}")
    for step in result["path"]:
        arrow = "-->" if step.get("direction", "out") == "out" else "<--"
        print(f"  {step['from']} {arrow}[{step['relation']} | {step['origin']}] {step['to']}")


def _print_report_text(result: dict) -> None:
    origins = result["edge_origins"]
    print(
        f"Graph Report: {result['total_nodes']} nodes, {result['total_edges']} edges "
        f"(EXTRACTED={origins.get('EXTRACTED', 0)}, INFERRED={origins.get('INFERRED', 0)}, "
        f"UNSPECIFIED={origins.get('UNSPECIFIED', 0)})"
    )
    print(f"Isolated nodes: {result['isolated_nodes_count']}")
    if result["god_nodes"]:
        print("God nodes:")
        for node in result["god_nodes"]:
            print(f"  {node['degree']:>3} (in={node['in_degree']}, out={node['out_degree']})  {node['id']} ({node['type']})")
    if result["directory_clusters"]:
        print("Directory clusters:")
        for name, count in result["directory_clusters"].items():
            print(f"  {name}: {count}")


def cmd_graph(args: argparse.Namespace, config: MemoryOSConfig) -> int:
    action = getattr(args, "graph_action", "")
    as_json = _is_json(args)

    if action == "explain":
        result = explain_node(config, args.query)
        if as_json:
            print(json.dumps(result, indent=2, ensure_ascii=False))
        elif result["found"]:
            _print_explain_text(result)
        else:
            print(f"Error: {result['error']}", file=sys.stderr)
        return 0 if result["found"] else 1

    if action == "dedupe":
        from memory_os.core.repository import MemoryRepository
        from memory_os.core.storage import FileSystemMemoryStorage
        from memory_os.toolkit.graph_dedupe import dedupe_graph

        result = dedupe_graph(MemoryRepository(FileSystemMemoryStorage(), config), dry_run=args.dry_run)
        if as_json:
            print(json.dumps(result, indent=2))
        else:
            verb = "would remove" if args.dry_run else "removed"
            print(f"{verb} {result['duplicate_nodes_removed']} duplicate node row(s), "
                  f"{result['duplicate_edges_removed']} duplicate edge row(s)")
        return 0

    if action == "path":
        result = shortest_path(
            config,
            args.source,
            args.target,
            max_depth=getattr(args, "max_depth", 8),
            directed=bool(getattr(args, "directed", False)),
        )
        if as_json:
            print(json.dumps(result, indent=2, ensure_ascii=False))
        elif result["found"]:
            _print_path_text(result)
        else:
            print(f"Error: {result.get('error', 'No path found')}", file=sys.stderr)
        return 0 if result["found"] else 1

    if action == "report":
        result = graph_report(config, top_n=getattr(args, "top_n", 10))
        if as_json:
            print(json.dumps(result, indent=2, ensure_ascii=False))
        else:
            _print_report_text(result)
        return 0

    print(f"Error: unknown graph action '{action}'", file=sys.stderr)
    return 1


def _flatten_csv_args(values: list[str]) -> list[str]:
    items: list[str] = []
    for raw in values or []:
        for part in str(raw).split(","):
            part = part.strip()
            if part:
                items.append(part)
    return items


def cmd_warn(args: argparse.Namespace, config: MemoryOSConfig) -> int:
    files = _flatten_csv_args(getattr(args, "files", []) or [])
    query = getattr(args, "query", "") or ""
    warnings = MemorySearcher(config).find_failed_attempts(files=files, query=query)
    payload = {
        "count": len(warnings),
        "files": files,
        "query": query,
        "warnings": warnings,
    }
    if _is_json(args):
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    elif not warnings:
        print("No active failed_attempt warnings matched.")
    else:
        print(f"Found {len(warnings)} failed_attempt warning(s):")
        for w in warnings:
            ev = f" [{', '.join(w['evidence'])}]" if w.get("evidence") else ""
            print(f"  [!] {w['id']}{ev}: {w['summary']}")
    return 0


def cmd_edge(args: argparse.Namespace, config: MemoryOSConfig) -> int:
    from memory_os.core.repository import MemoryRepository
    from memory_os.core.storage import FileSystemMemoryStorage
    from memory_os.toolkit.edge_ops import EdgeOpError, add_edges, remove_edges

    repo = MemoryRepository(FileSystemMemoryStorage(), config)
    try:
        if args.edge_action == "add":
            result = add_edges(
                repo,
                [{
                    "source": args.source,
                    "target": args.target,
                    "type": args.edge_type,
                    "reason": args.reason,
                    "evidence": [e for chunk in args.evidence for e in chunk.split(",") if e],
                    "confidence": args.confidence,
                }],
                protocol_level=args.protocol,
                dry_run=args.dry_run,
            )
            verb = "would add" if args.dry_run else "added"
        else:
            if (args.source is None) != (args.target is None) or (args.source and not args.edge_type):
                print("Error: give both source and target plus --type, or use --reason/--run-id", file=sys.stderr)
                return 2
            key = (args.source, args.target, args.edge_type) if args.source else None
            if key is None and args.edge_type:
                print("Error: --type alone is not a selector; add source and target", file=sys.stderr)
                return 2
            result = remove_edges(repo, key=key, reason=args.reason, run_id=args.run_id, dry_run=args.dry_run)
            verb = "would remove" if args.dry_run else "removed"
    except EdgeOpError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    if _is_json(args):
        print(json.dumps(result.to_dict(), indent=2))
    else:
        print(f"{verb} {len(result.keys)} edge(s) [run_id={result.run_id}]")
        for source, target, edge_type in result.keys:
            print(f"  {source} --{edge_type}--> {target}")
    return 0

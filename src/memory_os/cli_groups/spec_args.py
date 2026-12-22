"""Argument definitions for the commands in spec_cmds.py."""

import argparse
from typing import Any

from memory_os.cli_groups.spec_cmds import (
    cmd_approve,
    cmd_codebase,
    cmd_context,
    cmd_contract,
    cmd_evidence,
    cmd_review,
    cmd_review_pack,
    cmd_security_scan,
    cmd_spec,
    cmd_triage,
    cmd_workflows,
)


def register_spec_parsers(subparsers: Any) -> None:
    workflows_parser = subparsers.add_parser("workflows", help="Validate workflow TOML specs and build a manifest.")
    workflows_parser.add_argument("--format", choices={"json", "markdown"}, default="markdown")
    workflows_parser.add_argument("--write-manifest", action="store_true")
    workflows_parser.add_argument("--manifest-path", default="memory/workflow_manifest.json")
    workflows_parser.set_defaults(func=cmd_workflows)

    spec_parser = subparsers.add_parser(
        "spec",
        help="Create and validate spec-driven development artifacts.",
    )
    spec_subparsers = spec_parser.add_subparsers(dest="spec_action", required=True)

    spec_init_parser = spec_subparsers.add_parser("init", help="Create specs/<id>/ files.")
    spec_init_parser.add_argument("title", help="Feature or change title.")
    spec_init_parser.add_argument("--description", default="", help="Short goal statement.")
    spec_init_parser.add_argument("--id", help="Explicit feature id, e.g. 001-retrieval-router.")
    spec_init_parser.add_argument("--force", action="store_true", help="Overwrite existing spec files.")
    spec_init_parser.add_argument("--format", choices={"json", "text"}, default="text")
    spec_init_parser.set_defaults(func=cmd_spec)

    spec_constitution_parser = spec_subparsers.add_parser(
        "constitution",
        help="Create agent_context/CONSTITUTION.md if missing.",
    )
    spec_constitution_parser.add_argument("--force", action="store_true", help="Overwrite existing constitution.")
    spec_constitution_parser.add_argument("--format", choices={"json", "text"}, default="text")
    spec_constitution_parser.set_defaults(func=cmd_spec)

    spec_list_parser = spec_subparsers.add_parser("list", help="List local specs.")
    spec_list_parser.add_argument("--format", choices={"json", "text"}, default="text")
    spec_list_parser.set_defaults(func=cmd_spec)

    spec_analyze_parser = spec_subparsers.add_parser("analyze", help="Validate spec quality gates.")
    spec_analyze_parser.add_argument("feature", nargs="?", help="Feature id or unique prefix. Defaults to latest.")
    spec_analyze_parser.add_argument("--format", choices={"json", "markdown"}, default="markdown")
    spec_analyze_parser.set_defaults(func=cmd_spec)

    spec_sync_parser = spec_subparsers.add_parser("sync", help="Scan local spec files and sync requirements to the memory graph.")
    spec_sync_parser.add_argument("--format", choices={"json", "text"}, default="text")
    spec_sync_parser.set_defaults(func=cmd_spec)

    contract_parser = subparsers.add_parser(
        "contract",
        help="Derive a machine-readable contract from existing spec/plan artifacts.",
    )
    contract_subparsers = contract_parser.add_subparsers(dest="contract_action", required=True)

    contract_build_parser = contract_subparsers.add_parser("build", help="Build contract.json/contract.md for a spec.")
    contract_build_parser.add_argument("feature", nargs="?", help="Feature id or unique prefix. Defaults to latest.")
    contract_build_parser.add_argument("--risk-class", dest="risk_class", default=None, help="Override the inferred risk class (e.g. low, moderate, migration-risk).")
    contract_build_parser.add_argument("--force", action="store_true", help="Overwrite an existing contract.")
    contract_build_parser.add_argument("--format", choices={"json", "markdown"}, default="markdown")
    contract_build_parser.set_defaults(func=cmd_contract)

    context_parser = subparsers.add_parser(
        "context",
        help="Build a targeted, reproducible context pack instead of dumping the repo into the model.",
    )
    context_subparsers = context_parser.add_subparsers(dest="context_action", required=True)

    context_build_parser = context_subparsers.add_parser("build", help="Build a context pack from a task description and/or a contract file.")
    context_build_parser.add_argument("--task", default="", help="Task description used for relevance scoring.")
    context_build_parser.add_argument("--contract", default=None, help="Path to a contract.json/contract.md to seed task_summary/constraints/verification_plan.")
    context_build_parser.add_argument("--path", action="append", default=[], help="Repeatable root-relative file or directory to scan. Defaults to the project root.")
    context_build_parser.add_argument("--include-private", action="store_true", help="Opt in to files excluded by private/export-ignore policy.")
    context_build_parser.add_argument("--dry-run", action="store_true", help="Print the pack without writing it to agent_context/context_packs/.")
    context_build_parser.add_argument("--format", choices={"markdown", "json"}, default="markdown")
    context_build_parser.set_defaults(func=cmd_context)

    evidence_parser = subparsers.add_parser(
        "evidence",
        help="Build a verification evidence bundle: commands run, exit codes, changed files, gaps.",
    )
    evidence_subparsers = evidence_parser.add_subparsers(dest="evidence_action", required=True)

    evidence_init_parser = evidence_subparsers.add_parser("init", help="Create a new evidence bundle for a task.")
    evidence_init_parser.add_argument("--task", required=True, help="Task id.")
    evidence_init_parser.add_argument("--risk-class", dest="risk_class", default=None)
    evidence_init_parser.add_argument("--force", action="store_true")
    evidence_init_parser.add_argument("--dry-run", action="store_true")
    evidence_init_parser.add_argument("--format", choices={"json", "text"}, default="text")
    evidence_init_parser.set_defaults(func=cmd_evidence)

    evidence_add_command_parser = evidence_subparsers.add_parser("add-command", help="Run a command and record it (exit code + bounded, redacted output) in the bundle.")
    evidence_add_command_parser.add_argument("--task", required=True, help="Task id.")
    evidence_add_command_parser.add_argument("--dry-run", action="store_true", help="Run the command but do not save it to the bundle.")
    evidence_add_command_parser.add_argument("--format", choices={"json", "text"}, default="text")
    evidence_add_command_parser.add_argument("command", nargs=argparse.REMAINDER, help="-- <command and args to run>")
    evidence_add_command_parser.set_defaults(func=cmd_evidence)

    evidence_summarize_parser = evidence_subparsers.add_parser("summarize", help="Refresh changed files, append notes, and render a summary.")
    evidence_summarize_parser.add_argument("--task", required=True, help="Task id.")
    evidence_summarize_parser.add_argument("--manual-check", action="append", default=[], help="Repeatable: append a manual check note.")
    evidence_summarize_parser.add_argument("--known-gap", action="append", default=[], help="Repeatable: append a known gap.")
    evidence_summarize_parser.add_argument("--reviewer-note", action="append", default=[], help="Repeatable: append a reviewer note.")
    evidence_summarize_parser.add_argument("--dry-run", action="store_true")
    evidence_summarize_parser.add_argument("--format", choices={"json", "markdown"}, default="markdown")
    evidence_summarize_parser.set_defaults(func=cmd_evidence)

    evidence_verify_parser = evidence_subparsers.add_parser("verify", help="Exit non-zero unless every recorded command passed and risk_class is set.")
    evidence_verify_parser.add_argument("--task", required=True, help="Task id.")
    evidence_verify_parser.add_argument("--format", choices={"json", "text"}, default="text")
    evidence_verify_parser.set_defaults(func=cmd_evidence)

    review_pack_parser = subparsers.add_parser(
        "review-pack",
        help="Assemble contract + context pack + evidence into one reviewer-facing document.",
    )
    review_pack_parser.add_argument("--task", required=True, help="Task id (same id used for 'evidence init --task').")
    review_pack_parser.add_argument("--format", choices={"json", "markdown"}, default="markdown")
    review_pack_parser.set_defaults(func=cmd_review_pack)

    security_parser = subparsers.add_parser(
        "security",
        help="Offline secret and prompt-injection scan over local-first memory stores.",
    )
    security_subparsers = security_parser.add_subparsers(dest="security_action", required=True)
    security_scan_parser = security_subparsers.add_parser("scan", help="Scan memory/evidence/context-pack stores for secrets and injection markers.")
    security_scan_parser.add_argument("--profile", choices={"default", "private-docs", "context-artifacts", "docs", "all"}, default="default")
    security_scan_parser.add_argument("--format", choices={"json", "text"}, default="text")
    security_scan_parser.set_defaults(func=cmd_security_scan)

    codebase_parser = subparsers.add_parser("codebase", help="Index source code into the memory graph.")
    codebase_subparsers = codebase_parser.add_subparsers(dest="codebase_action", required=True)
    codebase_index_parser = codebase_subparsers.add_parser(
        "index",
        help="Index project files (Python, JS/TS, SQL, Markdown, TOML/JSON) through deterministic adapters.",
    )
    codebase_index_parser.add_argument("--source", default=".", help="Source directory relative to project root (default: project root).")
    codebase_index_parser.add_argument("--protocol-level", type=int, default=4)
    codebase_index_parser.add_argument("--dry-run", action="store_true")
    codebase_index_parser.add_argument("--format", choices={"json", "text"}, default="text")
    codebase_index_parser.set_defaults(func=cmd_codebase)

    review_parser = subparsers.add_parser("review", help="List all draft memory nodes pending human review.")
    review_parser.add_argument("--json", action="store_true", help="Output result as JSON.")
    review_parser.set_defaults(func=cmd_review)


    approve_parser = subparsers.add_parser("approve", help="Approve a draft memory node and mark it as verified.")
    approve_parser.add_argument("node_id", help="ID of the draft node to approve.")
    approve_parser.add_argument("--json", action="store_true", help="Output result as JSON.")
    approve_parser.set_defaults(func=cmd_approve)

    triage_parser = subparsers.add_parser(
        "triage",
        help="Interactively review draft nodes: approve (observed), reject (stale), tag, or skip.",
    )
    triage_parser.add_argument("--dry-run", action="store_true", help="List draft nodes without prompting.")
    triage_parser.add_argument("--json", action="store_true", help="List draft nodes as JSON without prompting.")
    triage_parser.set_defaults(func=cmd_triage)

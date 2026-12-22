#!/usr/bin/env python3
"""Portable Memory OS control CLI for project-local operations."""

from __future__ import annotations

import argparse
import io
from memory_os.core.agents import KNOWN_AGENTS
import shutil
import sys
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


from memory_os.cli_groups.task_cmds import cmd_task, cmd_plan, cmd_dispatch, cmd_comm, cmd_handoff
from memory_os.cli_groups.memory_cmds import cmd_snapshot, cmd_change_size, cmd_compact, cmd_sync, cmd_compress, cmd_link_infer, cmd_prune, cmd_transition, cmd_graph_map, cmd_query, cmd_backlinks, cmd_memory_browse, cmd_memory_write, cmd_memory_log, cmd_memory_show, cmd_memory_revert, cmd_memory_health, cmd_memory_curate, cmd_memory_dedup_candidates, cmd_memory_merge_preview, cmd_memory_merge_apply, cmd_unlinked, cmd_stats, cmd_rag, cmd_ingest_transcript, cmd_search, cmd_db_optimize
from memory_os.cli_groups.system_cmds import cmd_init, cmd_integrate, cmd_audit, cmd_switch_space, cmd_check_updates, cmd_validate, cmd_daemon, cmd_run_daemon_blocking, cmd_monitor, cmd_ui, cmd_resources, cmd_storage, cmd_telemetry, cmd_git_commit_safe, cmd_release_check, cmd_doctor, cmd_undo
from memory_os.cli_groups.llm_cmds import (cmd_idea, cmd_eval, cmd_route, cmd_budget, cmd_adapters_audit, cmd_mcp, cmd_run, cmd_provider, cmd_prompt, cmd_compile_prompt)
from memory_os.cli_groups.spec_cmds import (cmd_workflows, cmd_spec, cmd_contract, cmd_context, cmd_evidence, cmd_security_scan, cmd_review_pack, cmd_codebase, cmd_triage, cmd_review, cmd_approve)
from memory_os.cli_groups.misc_cmds import (cmd_giant_scan, cmd_pipeline, cmd_export_skills, cmd_skills)
from memory_os.cli_groups.graph_cmds import (cmd_edge, cmd_graph, cmd_warn)
from memory_os.cli_groups.standards_cmds import cmd_standards
from memory_os.cli_groups.session_cmds import register_session_parser
from memory_os.cli_groups.backup_cmds import register_backup_parser


# Load .env from the current working directory (the user's project root)
_env_file = Path.cwd() / ".env"
if _env_file.exists():
    for _line in _env_file.read_text(encoding="utf-8").splitlines():
        _line = _line.strip()
        if not _line or _line.startswith("#") or "=" not in _line:
            continue
        _k, _, _v = _line.partition("=")
        os.environ.setdefault(_k.strip(), _v.strip())

from memory_os import MemoryOSConfig
from memory_os.core.exceptions import ConfigInvalidError, SchemaVersionError

DEFAULT_WORKFLOWS = """# Workflows

Use two explicit workstreams:
- `product`: customer-facing product work.
- `memory_os`: internal shorthand for agent workflow, telemetry, repo analysis, and self-improvement tools.

Naming guard: `memory_os` is the internal command/workflow alias.

Step scale: 1 nano, 2 micro, 3 tiny, 4 little, 5 pretty little, 6 light mid,
7 mid, 8 high mid, 9 mid high, 10 big, 11 large, 12 giant.
"""

DEFAULT_AGENTS_BLOCK = """\n## Memory OS Integration

- Run `memory_os search "<topic>"` before making architectural or code changes.
- Record durable decisions via `memory_os memory write --type fact --summary "<fact>"` and run `memory_os sync`.
- For non-trivial feature work, run `memory_os spec init "<title>"` and keep spec/plan/tasks traceable.
- Run `memory_os validate` and `memory_os security scan` before committing.
"""

DEFAULT_WORKFLOW_TOMLS = {
    "chat.nano.toml": """id = "chat.nano"
step_min = 0
step_max = 2
level_min = 1
level_max = 18
model_policy = "cheap_free"
tools = ["search_memory"]
verification = ["schema_check"]

[memory_policy]
max_cards = 3
max_tokens = 1200

[escalation]
if_uncertainty_above = 0.6
escalate_to = "chat.standard"
""",
    "code.small.toml": """id = "code.small"
step_min = 3
step_max = 8
level_min = 26
level_max = 64
model_policy = "default"
tools = ["search_memory", "validate_memory"]
verification = ["test_run_required"]

[memory_policy]
max_cards = 10
max_tokens = 4000

[escalation]
if_risk_above = 0.5
escalate_to = "code.standard"
""",
    "architecture.giant.toml": """id = "architecture.giant"
step_min = 9
step_max = 13
level_min = 65
level_max = 100
model_policy = "large_reasoning"
tools = ["repo_index", "symbol_search", "test_runner", "adr_writer"]
verification = ["dry_run_required", "user_approval_required"]

[memory_policy]
root_files = ["AGENTS.md", "INDEX.md", "README.md"]
graph_depth = 3
require_evidence = true

[output]
format = "adr_proposal"
""",
}








































































































































































































class _CleanHelpFormatter(argparse.HelpFormatter):
    """Hides subcommands registered with help=argparse.SUPPRESS."""
    def _format_action(self, action):
        if action.help == argparse.SUPPRESS:
            return ""
        result = super()._format_action(action)
        # Also strip SUPPRESS entries from subparsers choice list
        if hasattr(action, "_choices_actions"):
            action._choices_actions = [
                a for a in action._choices_actions if a.help != argparse.SUPPRESS
            ]
        return result


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Memory OS project-local CLI.",
        formatter_class=_CleanHelpFormatter,
    )
    parser.add_argument("--root", default=".", help="Project root")
    parser.add_argument("--config", help="Path to memory_os.config.json file")
    parser.add_argument("--space", type=str, default="default", help="Memory space to operate on (e.g. default, user_persona)")
    subparsers = parser.add_subparsers(dest="command", required=True)

    init_parser = subparsers.add_parser("init", help="Create missing Memory OS control files.")
    init_parser.add_argument(
        "--with-workflows",
        action="store_true",
        help="Also scaffold optional workflows/*.toml and agent_context/WORKFLOWS.md.",
    )
    init_parser.add_argument("--json", action="store_true", help="Output result as JSON.")
    init_parser.set_defaults(func=cmd_init)

    integrate_parser = subparsers.add_parser("integrate", help="Add minimal Memory OS agent instructions.")
    integrate_parser.add_argument(
        "--install-git-hooks",
        action="store_true",
        help=(
            "Install pre-commit/post-commit Git hooks. The memory_os CLI is resolved at runtime "
            "($VIRTUAL_ENV, venv_auto, .venv, venv, env, PATH). Gate: release-check in the memory_os "
            "package repo; validate + security scan in consumer projects."
        ),
    )
    integrate_parser.add_argument("--json", action="store_true", help="Output result as JSON.")
    integrate_parser.set_defaults(func=cmd_integrate)

    audit_parser = subparsers.add_parser("audit", help="Audit Memory OS control-plane state.")
    audit_parser.add_argument("--format", choices={"json", "markdown"}, default="markdown")
    audit_parser.set_defaults(func=cmd_audit)

    validate_parser = subparsers.add_parser("validate", help="Validate task capsules and lifecycle JSONL.")
    validate_parser.add_argument("--json", action="store_true", help="Output result as JSON.")
    validate_parser.set_defaults(func=cmd_validate)

    standards_parser = subparsers.add_parser(
        "standards",
        help="Engineering standards baseline: list, show, install into project, report drift.",
    )
    standards_sub = standards_parser.add_subparsers(dest="standards_action", required=True)
    standards_list = standards_sub.add_parser("list", help="List checklist sections.")
    standards_show = standards_sub.add_parser("show", help="Print checklist sections with item ids.")
    standards_show.add_argument("--section", type=int, action="append", help="Section number (repeatable). Default: all.")
    standards_install = standards_sub.add_parser(
        "install",
        help="Install or upgrade the checklist copy, agent-file blocks, and policy nodes. Idempotent.",
    )
    standards_install.add_argument("--force", action="store_true", help="Overwrite a hand-edited checklist copy.")
    standards_install.add_argument("--json", action="store_true", help="Output result as JSON.")
    standards_install.add_argument("--dry-run", action="store_true", help="Print planned writes only.")
    standards_status = standards_sub.add_parser("status", help="Report drift. Exit 1 when install is needed.")
    standards_check = standards_sub.add_parser(
        "check",
        help="Check changed lines against machine-checkable items. Exit 1 on errors, 2 when it cannot run.",
    )
    check_scope = standards_check.add_mutually_exclusive_group()
    check_scope.add_argument("--staged", action="store_true", help="Check staged content (pre-commit).")
    check_scope.add_argument("--base", help="Check commits since the merge base with this ref (CI).")
    check_scope.add_argument("--all", action="store_true", help="Check every tracked file, old debt included.")
    for sub in (standards_list, standards_show, standards_status, standards_check):
        sub.add_argument("--format", choices=("text", "json"), default="text")
    standards_parser.set_defaults(func=cmd_standards)

    snapshot_parser = subparsers.add_parser("snapshot", help="Build compact memory snapshot for this repo.")
    snapshot_parser.add_argument("--write", action="store_true", help="Write agent_context/memory_snapshot.json")
    snapshot_parser.set_defaults(func=cmd_snapshot)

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

    change_size_parser = subparsers.add_parser(
        "change-size",
        help="Advisory small-batch warnings for the current uncommitted change set.",
    )
    change_size_parser.add_argument("--format", choices={"json", "text"}, default="text")
    change_size_parser.set_defaults(func=cmd_change_size)

    security_parser = subparsers.add_parser(
        "security",
        help="Offline secret and prompt-injection scan over local-first memory stores.",
    )
    security_subparsers = security_parser.add_subparsers(dest="security_action", required=True)
    security_scan_parser = security_subparsers.add_parser("scan", help="Scan memory/evidence/context-pack stores for secrets and injection markers.")
    security_scan_parser.add_argument("--profile", choices={"default", "private-docs", "context-artifacts", "docs", "all"}, default="default")
    security_scan_parser.add_argument("--format", choices={"json", "text"}, default="text")
    security_scan_parser.set_defaults(func=cmd_security_scan)

    prompt_parser = subparsers.add_parser(
        "prompt",
        help="List, show, render, or verify versioned prompt templates (no LLM call).",
    )
    prompt_subparsers = prompt_parser.add_subparsers(dest="prompt_action", required=True)

    prompt_list_parser = prompt_subparsers.add_parser("list", help="List all prompts with id/version/hash.")
    prompt_list_parser.add_argument("--format", choices={"json", "text"}, default="text")
    prompt_list_parser.set_defaults(func=cmd_prompt)

    prompt_show_parser = prompt_subparsers.add_parser("show", help="Show one prompt's metadata and body.")
    prompt_show_parser.add_argument("id", help="Prompt id (matches its filename stem).")
    prompt_show_parser.add_argument("--format", choices={"json", "text"}, default="text")
    prompt_show_parser.set_defaults(func=cmd_prompt)

    prompt_render_parser = prompt_subparsers.add_parser("render", help="Render a prompt body with {{var}} substitutions.")
    prompt_render_parser.add_argument("id", help="Prompt id.")
    prompt_render_parser.add_argument("--input", action="append", help="key=value, repeatable.")
    prompt_render_parser.add_argument("--format", choices={"json", "text"}, default="text")
    prompt_render_parser.set_defaults(func=cmd_prompt)

    prompt_verify_parser = prompt_subparsers.add_parser("verify", help="Check every prompt file has required frontmatter and a matching id.")
    prompt_verify_parser.add_argument("--format", choices={"json", "text"}, default="text")
    prompt_verify_parser.set_defaults(func=cmd_prompt)

    idea_parser = subparsers.add_parser(
        "idea",
        help="Expand a rough idea into a discovery-brief prompt (rendering only, no LLM call).",
    )
    idea_subparsers = idea_parser.add_subparsers(dest="idea_action", required=True)
    idea_expand_parser = idea_subparsers.add_parser("expand", help="Render the idea_expand prompt for a raw idea.")
    idea_expand_parser.add_argument("--text", required=True, help="The raw idea text.")
    idea_expand_parser.add_argument("--dry-run", action="store_true", help="Accepted for forward-compat; rendering is always dry (no LLM call exists yet).")
    idea_expand_parser.add_argument("--format", choices={"json", "markdown"}, default="markdown")
    idea_expand_parser.set_defaults(func=cmd_idea)

    route_parser = subparsers.add_parser("route", help="Route a task to a provider/model via LLMRouter (no network call).")
    route_parser.add_argument("--task", required=True, help="Free-text task description.")
    route_parser.add_argument("--format", choices={"json", "text"}, default="json")
    route_parser.set_defaults(func=cmd_route)

    budget_parser = subparsers.add_parser("budget", help="Token budget status.")
    budget_subparsers = budget_parser.add_subparsers(dest="budget_action", required=True)
    budget_status_parser = budget_subparsers.add_parser("status", help="Show daily token budget status.")
    budget_status_parser.add_argument("--format", choices={"json", "text"}, default="text")
    budget_status_parser.set_defaults(func=cmd_budget)

    provider_parser = subparsers.add_parser("provider", help="List or offline-test known model providers/adapters.")
    provider_subparsers = provider_parser.add_subparsers(dest="provider_action", required=True)
    provider_list_parser = provider_subparsers.add_parser("list", help="List known providers and adapter/config status.")
    provider_list_parser.add_argument("--format", choices={"json", "text"}, default="text")
    provider_list_parser.set_defaults(func=cmd_provider)
    provider_test_parser = provider_subparsers.add_parser("test", help="Offline-only readiness check for one provider (no network call).")
    provider_test_parser.add_argument("name", help="Provider name (see 'provider list').")
    provider_test_parser.add_argument("--format", choices={"json", "text"}, default="text")
    provider_test_parser.set_defaults(func=cmd_provider)

    adapters_parser = subparsers.add_parser("adapters", help="Audit optional adapter availability (offline, no network).")
    adapters_subparsers = adapters_parser.add_subparsers(dest="adapters_action", required=True)
    adapters_audit_parser = adapters_subparsers.add_parser("audit", help="Report install status for every optional adapter.")
    adapters_audit_parser.add_argument("--format", choices={"json", "text"}, default="text")
    adapters_audit_parser.set_defaults(func=cmd_adapters_audit)

    mcp_parser = subparsers.add_parser("mcp", help="MCP capability manifest/audit/serve (optional, least-privilege by default).")
    mcp_subparsers = mcp_parser.add_subparsers(dest="mcp_action", required=True)
    mcp_manifest_parser = mcp_subparsers.add_parser("manifest", help="Show the allowed/denied MCP tool manifest.")
    mcp_manifest_parser.set_defaults(func=cmd_mcp)
    mcp_audit_parser = mcp_subparsers.add_parser("audit", help="Report MCP SDK availability and tool counts (offline).")
    mcp_audit_parser.set_defaults(func=cmd_mcp)
    mcp_serve_parser = mcp_subparsers.add_parser("serve", help="Dry-run by default; --write attempts a real server (not implemented in this stage).")
    mcp_serve_parser.add_argument("--write", action="store_true", help="Attempt a real MCP server instead of a dry-run description.")
    mcp_serve_parser.set_defaults(func=cmd_mcp)
    for p in (mcp_manifest_parser, mcp_audit_parser, mcp_serve_parser):
        p.add_argument("--format", choices={"json", "text"}, default="json")

    run_parser = subparsers.add_parser("run", help="Lightweight native run/checkpoint records (no workflow engine; see Stage 14).")
    run_subparsers = run_parser.add_subparsers(dest="run_action", required=True)
    run_start_parser = run_subparsers.add_parser("start", help="Start a new run record.")
    run_start_parser.add_argument("--workflow", required=True, help="Workflow name, e.g. idea-to-spec.")
    run_start_parser.add_argument("--inputs", help="JSON object string of inputs.")
    run_start_parser.set_defaults(func=cmd_run)
    run_status_parser = run_subparsers.add_parser("status", help="Show one run's current record.")
    run_status_parser.add_argument("run_id")
    run_status_parser.set_defaults(func=cmd_run)
    run_resume_parser = run_subparsers.add_parser("resume", help="Return the persisted state for a run (no re-execution).")
    run_resume_parser.add_argument("run_id")
    run_resume_parser.set_defaults(func=cmd_run)
    run_complete_parser = run_subparsers.add_parser("complete", help="Mark a run completed with outputs.")
    run_complete_parser.add_argument("run_id")
    run_complete_parser.add_argument("--outputs", help="JSON object string of outputs.")
    run_complete_parser.set_defaults(func=cmd_run)
    run_abort_parser = run_subparsers.add_parser("abort", help="Mark a run aborted.")
    run_abort_parser.add_argument("run_id")
    run_abort_parser.set_defaults(func=cmd_run)
    run_list_parser = run_subparsers.add_parser("list", help="List all run records.")
    run_list_parser.set_defaults(func=cmd_run)
    for p in (run_start_parser, run_status_parser, run_resume_parser, run_complete_parser, run_abort_parser, run_list_parser):
        p.add_argument("--format", choices={"json", "text"}, default="text")

    eval_parser = subparsers.add_parser(
        "eval",
        help="Run local-deterministic and optional LLM-judge eval suites for nondeterministic surfaces.",
    )
    eval_subparsers = eval_parser.add_subparsers(dest="eval_action", required=True)

    eval_list_parser = eval_subparsers.add_parser("list", help="List available eval suites.")
    eval_list_parser.add_argument("--format", choices={"json", "text"}, default="text")
    eval_list_parser.set_defaults(func=cmd_eval)

    eval_run_parser = eval_subparsers.add_parser("run", help="Run one eval suite by name.")
    eval_run_parser.add_argument("suite", help="Suite name (see 'eval list').")
    eval_run_parser.add_argument("--format", choices={"json", "text"}, default="text")
    eval_run_parser.set_defaults(func=cmd_eval)

    eval_compare_parser = eval_subparsers.add_parser("compare", help="Diff two saved 'eval run --format json' result files.")
    eval_compare_parser.add_argument("baseline", help="Path to a saved baseline result JSON file.")
    eval_compare_parser.add_argument("candidate", help="Path to a saved candidate result JSON file.")
    eval_compare_parser.add_argument("--format", choices={"json", "text"}, default="text")
    eval_compare_parser.set_defaults(func=cmd_eval)

    eval_export_parser = eval_subparsers.add_parser("export", help="Export a suite to a best-effort Inspect AI / promptfoo config shape.")
    eval_export_parser.add_argument("suite", help="Suite name (see 'eval list').")
    eval_export_parser.add_argument("--target", choices={"inspect", "promptfoo"}, required=True)
    eval_export_parser.set_defaults(func=cmd_eval)

    compact_parser = subparsers.add_parser(
        "compact",
        help="Parse task capsules to extract new memory nodes and edges via LLM.",
    )
    compact_parser.add_argument("--provider", help="Optional provider override (ollama, gemini, groq, openrouter, openai). Default: local Ollama first, then free cloud tiers.")
    compact_parser.add_argument("--model", help="Optional model override")
    compact_parser.set_defaults(func=cmd_compact)

    sync_parser = subparsers.add_parser(
        "sync",
        help="Sync JSONL memory nodes to SQLite FTS5 graph database.",
    )
    sync_parser.add_argument("--json", action="store_true", help="Output result as JSON.")
    sync_parser.set_defaults(func=cmd_sync)

    export_skills_parser = subparsers.add_parser(
        "export-skills",
        help="Export Memory OS write-skills for Claude Code to .claude/skills/ directory.",
    )
    export_skills_parser.set_defaults(func=cmd_export_skills)

    skills_parser = subparsers.add_parser(
        "skills",
        help="Manage repo-local Memory OS skill packs.",
    )
    skills_subparsers = skills_parser.add_subparsers(dest="skills_action", required=True)

    skills_list_parser = skills_subparsers.add_parser("list", help="List local skills.")
    skills_list_parser.add_argument("--skills-dir", default="skills")
    skills_list_parser.add_argument("--format", choices={"text", "json"}, default="text")
    skills_list_parser.set_defaults(func=cmd_skills)

    skills_validate_parser = skills_subparsers.add_parser("validate", help="Validate local skills.")
    skills_validate_parser.add_argument("--skills-dir", default="skills")
    skills_validate_parser.add_argument("--format", choices={"text", "json"}, default="text")
    skills_validate_parser.set_defaults(func=cmd_skills)

    skills_sync_parser = skills_subparsers.add_parser("sync", help="Sync local skills into agent-native directories.")
    skills_sync_parser.add_argument("--skills-dir", default="skills")
    skills_sync_parser.add_argument("--agent", action="append", choices=list(KNOWN_AGENTS) + ["claude-code", "antigravity"])
    skills_sync_parser.add_argument("--dry-run", action="store_true")
    skills_sync_parser.add_argument("--format", choices={"text", "json"}, default="text")
    skills_sync_parser.set_defaults(func=cmd_skills)

    skills_lock_parser = skills_subparsers.add_parser("lock", help="Generate/update deterministic skills.lock.json manifest.")
    skills_lock_parser.add_argument("--skills-dir", default="skills")
    skills_lock_parser.add_argument("--format", choices={"text", "json"}, default="text")
    skills_lock_parser.set_defaults(func=cmd_skills)

    skills_refresh_parser = skills_subparsers.add_parser("refresh", help="Refresh remote-sourced skill packs.")
    skills_refresh_parser.add_argument("name", nargs="?", help="Skill name to refresh. If omitted, requires --all.")
    skills_refresh_parser.add_argument("--all", action="store_true", help="Refresh all remote-sourced skills.")
    skills_refresh_parser.add_argument("--skills-dir", default="skills")
    skills_refresh_parser.add_argument("--format", choices={"text", "json"}, default="text")
    skills_refresh_parser.set_defaults(func=cmd_skills)

    compress_parser = subparsers.add_parser(
        "compress",
        help="Use LLM to semantically merge verified memory nodes.",
    )
    compress_parser.add_argument("--provider", help="Optional provider override (ollama, gemini, groq, openrouter, openai). Default: local Ollama first, then free cloud tiers.")
    compress_parser.add_argument("--model", help="Optional model override")
    compress_parser.add_argument("--dry-run", action="store_true", help="Show what would be merged without writing.")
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
    link_infer_parser.set_defaults(func=cmd_link_infer)

    pipeline_parser = subparsers.add_parser(
        "pipeline",
        help="Run a named sequence of memory_os operations in one command.",
    )
    pipeline_parser.add_argument(
        "name",
        nargs="?",
        default="list",
        help="Pipeline name: ingest | refresh | full | custom | list (default: list).",
    )
    pipeline_parser.add_argument(
        "steps",
        nargs="*",
        help="For 'custom' pipeline: sequence of memory_os subcommands to run.",
    )
    pipeline_parser.add_argument("--notion-key", default=None, help="Notion API key (triggers notion-sync step).")
    pipeline_parser.add_argument("--notion-db", default=None, help="Notion database ID.")
    pipeline_parser.add_argument("--provider", default=None, help="LLM provider for LLM steps.")
    pipeline_parser.add_argument("--model", default=None, help="LLM model override.")
    pipeline_parser.add_argument("--dry-run", action="store_true", help="Print steps without executing.")
    pipeline_parser.set_defaults(func=cmd_pipeline)

    prune_parser = subparsers.add_parser(
        "prune",
        help="Archive stale and superseded memory nodes and edges.",
    )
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

    giant_scan_parser = subparsers.add_parser("giant-scan", help=argparse.SUPPRESS)
    giant_scan_parser.add_argument("--provider", default="gemini")
    giant_scan_parser.add_argument("--model", default="gemini-2.5-pro")
    giant_scan_parser.add_argument("--force", action="store_true")
    giant_scan_parser.add_argument("--dry-run", action="store_true")
    giant_scan_parser.add_argument("--format", choices={"json", "markdown"}, default="markdown")
    giant_scan_parser.add_argument("--target-dir", default=None)
    giant_scan_parser.set_defaults(func=cmd_giant_scan)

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
    stats_parser.set_defaults(func=cmd_stats)

    rag_parser = subparsers.add_parser("rag", help=argparse.SUPPRESS)
    rag_parser.add_argument("query")
    rag_parser.set_defaults(func=cmd_rag)

    ingest_parser = subparsers.add_parser("ingest-transcript", help=argparse.SUPPRESS)
    ingest_parser.add_argument("log_file")
    ingest_parser.add_argument("--provider", default="gemini")
    ingest_parser.add_argument("--model", default="")
    ingest_parser.set_defaults(func=cmd_ingest_transcript)

    compile_parser = subparsers.add_parser("compile-prompt", help=argparse.SUPPRESS)
    compile_parser.set_defaults(func=cmd_compile_prompt)

    daemon_parser = subparsers.add_parser("daemon", help=argparse.SUPPRESS)
    daemon_parser.add_argument("daemon_action", choices=["start", "stop", "status", "sync"])
    daemon_parser.add_argument("--log-file")
    daemon_parser.set_defaults(func=cmd_daemon)

    monitor_parser = subparsers.add_parser("monitor", help=argparse.SUPPRESS)
    monitor_parser.add_argument("--all", action="store_true")
    monitor_parser.set_defaults(func=cmd_monitor)

    internal_daemon_parser = subparsers.add_parser("_run_daemon_blocking", help=argparse.SUPPRESS)
    internal_daemon_parser.add_argument("log_file")
    internal_daemon_parser.set_defaults(func=cmd_run_daemon_blocking)

    review_parser = subparsers.add_parser("review", help="List all draft memory nodes pending human review.")
    review_parser.add_argument("--json", action="store_true", help="Output result as JSON.")
    review_parser.set_defaults(func=cmd_review)
    
    approve_parser = subparsers.add_parser("approve", help="Approve a draft memory node and mark it as verified.")
    approve_parser.add_argument("node_id", help="ID of the draft node to approve.")
    approve_parser.add_argument("--json", action="store_true", help="Output result as JSON.")
    approve_parser.set_defaults(func=cmd_approve)

    db_optimize_parser = subparsers.add_parser("db-optimize", help=argparse.SUPPRESS)
    db_optimize_parser.set_defaults(func=cmd_db_optimize)

    triage_parser = subparsers.add_parser(
        "triage",
        help="Interactively review draft nodes: approve (observed), reject (stale), tag, or skip.",
    )
    triage_parser.add_argument("--dry-run", action="store_true", help="List draft nodes without prompting.")
    triage_parser.set_defaults(func=cmd_triage)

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

    ui_parser = subparsers.add_parser("ui", help="Start the Memory OS Visualizer UI server.")
    ui_parser.add_argument("--port", type=int, default=8080, help="Port to run the UI server on.")
    ui_parser.set_defaults(func=cmd_ui)





    doctor_parser = subparsers.add_parser("doctor", help="Check system dependencies, files, DB, and environment.")
    doctor_parser.add_argument("--format", choices={"json", "text"}, default="text")
    doctor_parser.set_defaults(func=cmd_doctor)

    resources_parser = subparsers.add_parser(
        "resources",
        help="Snapshot free disk space, SQLite DB/WAL size, and JSONL size against configured budgets.",
    )
    resources_subparsers = resources_parser.add_subparsers(dest="resources_action")
    resources_parser.add_argument("--format", choices={"json", "text"}, default="text")
    resources_parser.set_defaults(func=cmd_resources)

    resources_snapshot_parser = resources_subparsers.add_parser("snapshot", help="Report disk/SQLite/JSONL resource health.")
    resources_snapshot_parser.add_argument("--format", choices={"json", "text"}, default="text")
    resources_snapshot_parser.set_defaults(func=cmd_resources)

    storage_parser = subparsers.add_parser(
        "storage",
        help="Recommend a storage tier (sqlite / local_postgres / cloud_postgres) from measured local signals. Advisory only — never migrates anything.",
    )
    storage_subparsers = storage_parser.add_subparsers(dest="storage_action")
    storage_parser.add_argument("--format", choices={"json", "text"}, default="text")
    storage_parser.set_defaults(func=cmd_storage)

    storage_advise_parser = storage_subparsers.add_parser("advise", help="Report the recommended storage tier and why.")
    storage_advise_parser.add_argument("--format", choices={"json", "text"}, default="text")
    storage_advise_parser.set_defaults(func=cmd_storage)

    resources_compact_parser = resources_subparsers.add_parser("compact", help="Run bounded local resource compaction actions.")
    resources_compact_parser.add_argument("--format", choices={"json", "text"}, default="text")
    resources_compact_parser.add_argument("--dry-run", action="store_true")
    resources_compact_parser.set_defaults(func=cmd_resources)

    telemetry_parser = subparsers.add_parser(
        "telemetry",
        help="Audit or prune bounded telemetry/performance tables.",
    )
    telemetry_subparsers = telemetry_parser.add_subparsers(dest="telemetry_action", required=True)

    telemetry_audit_parser = telemetry_subparsers.add_parser("audit", help="Report row counts and DB size against configured caps.")
    telemetry_audit_parser.add_argument("--format", choices={"json", "text"}, default="text")
    telemetry_audit_parser.set_defaults(func=cmd_telemetry)

    telemetry_prune_parser = telemetry_subparsers.add_parser("prune", help="Delete rows past retention_days and trim down to max_rows_per_table.")
    telemetry_prune_parser.add_argument("--format", choices={"json", "text"}, default="text")
    telemetry_prune_parser.add_argument("--dry-run", action="store_true", help="Report what would be pruned without deleting anything.")
    telemetry_prune_parser.set_defaults(func=cmd_telemetry)

    release_check_parser = subparsers.add_parser(
        "release-check",
        help="Run deterministic local gates before private or public publishing.",
    )
    release_check_parser.add_argument("--target", choices={"private", "public"}, default="private")
    release_check_parser.add_argument("--format", choices={"json", "text"}, default="text")
    release_check_parser.set_defaults(func=cmd_release_check)

    from memory_os.toolkit.mcp_installer import (
        VALID_CLIENTS,
        VALID_SCOPES,
        handle_mcp_install_cli,
    )

    mcp_install_parser = subparsers.add_parser(
        "mcp-install",
        help="Install Memory OS stdio MCP configuration for Claude Code, Cursor, or Codex.",
    )
    mcp_install_parser.add_argument("--client", required=True, choices=VALID_CLIENTS)
    mcp_install_parser.add_argument("--scope", default="project", choices=VALID_SCOPES)
    mcp_install_parser.add_argument("--python", default=None, help="Explicit Python interpreter path.")
    mcp_install_parser.add_argument("--dry-run", action="store_true")
    mcp_install_parser.add_argument("--format", choices={"text", "json"}, default="text")
    mcp_install_parser.set_defaults(func=handle_mcp_install_cli)

    from memory_os.toolkit.output_indexer import (
        DEFAULT_TIMEOUT_SEC,
        handle_exec_indexed_cli,
        handle_exec_search_cli,
    )

    exec_indexed_parser = subparsers.add_parser(
        "exec-indexed",
        help="Run a command (or read --stdin) and offload large output into SQLite FTS5.",
    )
    exec_indexed_parser.add_argument("--threshold", type=int, default=4096, help="Byte threshold before indexing (default 4096).")
    exec_indexed_parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT_SEC, help="Command timeout in seconds (default 120.0).")
    exec_indexed_parser.add_argument("--stdin", action="store_true", help="Read output from stdin instead of executing a command.")
    exec_indexed_parser.add_argument("--json", action="store_true", help="Emit JSON result to stdout.")
    exec_indexed_parser.add_argument("cmd", nargs=argparse.REMAINDER, help="Command and arguments to execute (after --).")
    exec_indexed_parser.set_defaults(func=handle_exec_indexed_cli)

    exec_search_parser = subparsers.add_parser(
        "exec-search",
        help="Search indexed tool output chunks by run_id using BM25 FTS5.",
    )
    exec_search_parser.add_argument("run_id", help="Indexed run ID returned by exec-indexed.")
    exec_search_parser.add_argument("query", help="Search query.")
    exec_search_parser.add_argument("--limit", type=int, default=5, help="Max chunks to return (default 5).")
    exec_search_parser.add_argument("--json", action="store_true", help="Emit JSON result to stdout.")
    exec_search_parser.set_defaults(func=handle_exec_search_cli)

    git_commit_safe_parser = subparsers.add_parser(
        "git-commit-safe",
        help="Stage exactly the given files and commit under a mutex, to avoid sweeping concurrent agents' WIP.",
    )
    git_commit_safe_parser.add_argument("files", nargs="+", help="Files to stage for this commit.")
    git_commit_safe_parser.add_argument("-m", "--message", required=True, help="Commit message.")
    git_commit_safe_parser.set_defaults(func=cmd_git_commit_safe)

    check_updates_parser = subparsers.add_parser(
        "check-updates",
        help="Check the upstream URL for memory_os and read agent contribution rules."
    )
    check_updates_parser.set_defaults(func=cmd_check_updates)

    switch_space_parser = subparsers.add_parser(
        "switch-space",
        help="Switch the background daemon to a different memory space."
    )
    switch_space_parser.add_argument("target_space", help="Name of the space to switch to (e.g. default, user_persona)")
    switch_space_parser.set_defaults(func=cmd_switch_space)

    undo_parser = subparsers.add_parser(
        "undo",
        help="Universal undo command to revert memory events, patch store changes, or git changes for a task.",
    )
    undo_parser.add_argument("--task-id", help="Target task ID to undo.")
    undo_parser.add_argument("--dry-run", action="store_true", help="Perform a dry run without applying changes.")
    undo_parser.add_argument("--json", action="store_true", help="Output result as JSON.")
    undo_parser.set_defaults(func=cmd_undo)

    # ------------------------------------------------------------------ #
    # Agentic OS — Phase 3: Router Plan                                    #
    # ------------------------------------------------------------------ #
    plan_parser = subparsers.add_parser(
        "plan",
        help="Produce an execution plan for a task (Phase 3 — Router Plan).",
    )
    plan_parser.add_argument("--task-id", dest="task_id", default=None,
                             help="Task ID from the task kernel.")
    plan_parser.add_argument("--text", default="", help="Free-text task description (if no task-id).")
    plan_parser.add_argument("--risk", choices=["low", "medium", "high"], default="low")
    plan_parser.add_argument("--capabilities", default="",
                             help="Comma-separated required capabilities (if no task-id).")
    plan_parser.add_argument("--json", action="store_true")
    plan_parser.set_defaults(func=cmd_plan)

    # ------------------------------------------------------------------ #
    # Agentic OS — Phase 4: Dispatch                                       #
    # ------------------------------------------------------------------ #
    dispatch_parser = subparsers.add_parser(
        "dispatch",
        help="Dispatch a task to an agent adapter and write evidence (Phase 4).",
    )
    dispatch_parser.add_argument("--task-id", dest="task_id", default=None)
    dispatch_parser.add_argument("--adapter",
                                 choices=["auto", "shell", "script", "local_model",
                                          "claude", "codex", "agy"],
                                 default="auto",
                                 help="Force a specific adapter (default: auto from RouterPlan).")
    dispatch_parser.add_argument("--cmd", default=None,
                                 help="Command to run (for shell/script adapters).")
    dispatch_parser.add_argument("--text", default="",
                                 help="Prompt text (for local_model adapter).")
    dispatch_parser.add_argument("--dry-run", dest="dry_run", action="store_true",
                                 help="Show what would be dispatched without executing.")
    dispatch_parser.add_argument("--timeout", type=float, default=300.0,
                                 help="Timeout in seconds for CLI agent adapters (default 300).")
    dispatch_parser.add_argument("--json", action="store_true")
    dispatch_parser.set_defaults(func=cmd_dispatch)

    # ------------------------------------------------------------------ #
    # Agentic OS — Handoff Builder                                         #
    # ------------------------------------------------------------------ #
    handoff_parser = subparsers.add_parser(
        "handoff",
        help="Build a handoff context pack markdown for agent-to-agent transitions.",
    )
    handoff_subs = handoff_parser.add_subparsers(dest="handoff_action", required=True)

    handoff_build = handoff_subs.add_parser("build", help="Generate handoff markdown for a task.")
    handoff_build.add_argument("--task-id", dest="task_id", required=True)
    handoff_build.add_argument("--output", default=None,
                               help="Output path (default: agent_context/context_packs/handoff_<id>.md)")
    handoff_build.add_argument("--print", dest="print_output", action="store_true",
                               help="Also print the markdown to stdout.")
    handoff_build.add_argument("--json", action="store_true", help="Output result as JSON.")
    handoff_build.set_defaults(func=cmd_handoff)

    register_session_parser(subparsers)
    register_backup_parser(subparsers)

    # ------------------------------------------------------------------ #
    # Agent Communication Toolkit                                         #
    # ------------------------------------------------------------------ #
    comm_parser = subparsers.add_parser(
        "comm",
        help="Send tmux-backed inter-agent messages and read compact inbox summaries.",
    )
    comm_subparsers = comm_parser.add_subparsers(dest="comm_action", required=True)

    comm_send = comm_subparsers.add_parser("send", help="Send a message to an agent or orchestrator via tmux.")
    comm_send.add_argument("recipient", help="Target agent id or tmux session alias (claude, codex, agy, ...).")
    comm_send.add_argument("message", help="Message text to send.")
    comm_send.add_argument("--kind", choices=["TASK_ASSIGN", "STATUS_REPORT"], required=True, help="Strict message kind for small-context agents.")
    comm_send.add_argument("--sender", default=None, help="Sender id recorded in the event log.")
    comm_send.add_argument("--task-id", dest="task_id", required=True, help="Task id for event correlation.")
    comm_send.add_argument("--tmux-target", dest="tmux_target", default=None, help="Override the tmux target directly.")
    comm_send.add_argument("--no-unlock", dest="no_unlock", action="store_true", help="Skip Escape/Enter unlock preamble.")
    comm_send.add_argument("--json", action="store_true")
    comm_send.set_defaults(func=cmd_comm)

    comm_inbox = comm_subparsers.add_parser("inbox", help="Show active tasks and UNREAD messages; advances the read cursor.")
    comm_inbox.add_argument("--recipient", default=None, help="Inbox owner; defaults to MEMORY_OS_AGENT_ID or claude.")
    comm_inbox.add_argument("--task-id", dest="task_id", default=None, help="Limit to one task id (does not advance cursor).")
    comm_inbox.add_argument("--limit", type=int, default=20, help="Max tasks/messages to show.")
    comm_inbox.add_argument("--all", action="store_true", help="Show already-read messages too.")
    comm_inbox.add_argument("--peek", action="store_true", help="Show unread without advancing the cursor.")
    comm_inbox.add_argument("--rewind", action="store_true", help="Reset the read cursor to 0 before listing.")
    comm_inbox.add_argument("--json", action="store_true")
    comm_inbox.set_defaults(func=cmd_comm)

    comm_read = comm_subparsers.add_parser("read", help="Print the full body of one inbox message by its [#id].")
    comm_read.add_argument("msg_id", type=int, help="Message id shown as [#N] in inbox listing.")
    comm_read.add_argument("--recipient", default=None, help="Inbox owner; defaults to MEMORY_OS_AGENT_ID or claude.")
    comm_read.add_argument("--json", action="store_true")
    comm_read.set_defaults(func=cmd_comm)

    comm_rotate = comm_subparsers.add_parser("rotate", help="Archive old event/inbox log lines, keeping the hot tail; read cursors are rebased.")
    comm_rotate.add_argument("--json", action="store_true", help="Output result as JSON.")
    comm_rotate.set_defaults(func=cmd_comm)

    comm_status = comm_subparsers.add_parser("status", help="Show tmux connectivity and recent comm activity.")
    comm_status.add_argument("--json", action="store_true")
    comm_status.set_defaults(func=cmd_comm)

    comm_resume = comm_subparsers.add_parser("resume", help="Show a compact resume report after context loss or chat reset.")
    comm_resume.add_argument("--limit", type=int, default=5, help="Max completed STATUS_REPORT events to include.")
    comm_resume.add_argument("--json", action="store_true")
    comm_resume.set_defaults(func=cmd_comm)

    comm_feed = comm_subparsers.add_parser("feed", help="Show live timeline of inter-agent communication events.")
    comm_feed.add_argument("--limit", type=int, default=30, help="Max events to show.")
    comm_feed.add_argument("--json", action="store_true")
    comm_feed.add_argument("--new", action="store_true", help="Only events since the last --new call (global cursor).")
    comm_feed.add_argument("--watch", action="store_true", help="Tail task_events.jsonl in real-time (Ctrl-C to stop).")
    comm_feed.set_defaults(func=cmd_comm)

    feed_parser = subparsers.add_parser("feed", help="Show live timeline of inter-agent communication events.")
    feed_parser.add_argument("--limit", type=int, default=30, help="Max events to show.")
    feed_parser.add_argument("--json", action="store_true")
    feed_parser.add_argument("--new", action="store_true", help="Only events since the last --new call (global cursor).")
    feed_parser.add_argument("--watch", action="store_true", help="Tail task_events.jsonl in real-time (Ctrl-C to stop).")
    feed_parser.set_defaults(func=lambda args, config: cmd_comm(argparse.Namespace(comm_action="feed", root=args.root, limit=args.limit, json=args.json, new=args.new, watch=args.watch), config))

    # ------------------------------------------------------------------ #
    # Tmux Automation & Control                                          #
    # ------------------------------------------------------------------ #
    task_parser = subparsers.add_parser("task", help="File-backed task kernel (create, list, claim, status…)")
    task_subs = task_parser.add_subparsers(dest="task_action", required=True)

    task_create = task_subs.add_parser("create", help="Create a new task.")
    task_create.add_argument("--title", required=True, help="Short task title.")
    task_create.add_argument("--goal", default="", help="Detailed goal description.")
    task_create.add_argument("--risk", choices=["low", "medium", "high"], default="low")
    task_create.add_argument("--capabilities", default="", help="Comma-separated required capabilities.")
    task_create.add_argument("--done-criteria", dest="done_criteria", default=None)
    task_create.add_argument("--json", action="store_true")
    task_create.set_defaults(func=cmd_task)

    task_list = task_subs.add_parser("list", help="List tasks, optionally filtered.")
    task_list.add_argument("--status", choices=["pending", "claimed", "running", "blocked", "review", "done"], default=None)
    task_list.add_argument("--agent", default=None, help="Filter by assigned agent id.")
    task_list.add_argument("--risk", choices=["low", "medium", "high"], default=None)
    task_list.add_argument("--json", action="store_true")
    task_list.set_defaults(func=cmd_task)

    task_status = task_subs.add_parser("status", help="Show full status of a task including event history.")
    task_status.add_argument("task_id")
    task_status.add_argument("--json", action="store_true")
    task_status.set_defaults(func=cmd_task)

    task_claim = task_subs.add_parser("claim", help="Claim a pending task for an agent.")
    task_claim.add_argument("task_id")
    task_claim.add_argument("--agent", required=True, help="Agent id claiming the task.")
    task_claim.add_argument("--lease-minutes", dest="lease_minutes", type=int, default=30)
    task_claim.add_argument("--json", action="store_true", help="Output result as JSON.")
    task_claim.set_defaults(func=cmd_task)

    task_start = task_subs.add_parser("start", help="Transition claimed → running.")
    task_start.add_argument("task_id")
    task_start.add_argument("--json", action="store_true", help="Output result as JSON.")
    task_start.set_defaults(func=cmd_task)

    task_block = task_subs.add_parser("block", help="Block a running/claimed task.")
    task_block.add_argument("task_id")
    task_block.add_argument("--reason", required=True)
    task_block.add_argument("--json", action="store_true", help="Output result as JSON.")
    task_block.set_defaults(func=cmd_task)

    task_review = task_subs.add_parser("review", help="Move running task to review.")
    task_review.add_argument("task_id")
    task_review.add_argument("--summary", default=None)
    task_review.add_argument("--json", action="store_true", help="Output result as JSON.")
    task_review.set_defaults(func=cmd_task)

    task_done = task_subs.add_parser("done", help="Mark a task as done.")
    task_done.add_argument("task_id")
    task_done.add_argument("--summary", default=None)
    task_done.add_argument("--json", action="store_true", help="Output result as JSON.")
    task_done.set_defaults(func=cmd_task)

    task_unclaim = task_subs.add_parser("unclaim", help="Release a claim; task returns to pending.")
    task_unclaim.add_argument("task_id")
    task_unclaim.add_argument("--json", action="store_true", help="Output result as JSON.")
    task_unclaim.set_defaults(func=cmd_task)

    task_leases = task_subs.add_parser("leases", help="Show active and stale leases.")
    task_leases.add_argument("--json", action="store_true")
    task_leases.set_defaults(func=cmd_task)

    task_events = task_subs.add_parser("events", help="Show task event log.")
    task_events.add_argument("task_id", nargs="?", default=None, help="Filter to this task id (all if omitted).")
    task_events.add_argument("--limit", type=int, default=None)
    task_events.add_argument("--json", action="store_true")
    task_events.set_defaults(func=cmd_task)

    # ------------------------------------------------------------------ #
    # Agentic OS — Agent Registry (Phase 2)                               #
    # ------------------------------------------------------------------ #
    return parser


def main() -> int:
    # Piped stdout on Windows defaults to a legacy code page and fails on non-Latin text.
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(encoding="utf-8")
    if len(sys.argv) == 1:
        parser = build_parser()
        parser.print_help()
        return 0

    parser = build_parser()
    args = parser.parse_args()
    
    config_path = args.config
    if not config_path and args.root:
        # Always derive config_path from --root, even if the config file
        # doesn't exist there yet — MemoryOSConfig already defaults missing
        # config to built-in values, and root_dir comes from config_path's
        # parent, so falling through to cwd here would silently operate on
        # the wrong directory instead of the one the caller asked for.
        root_path = Path(args.root).resolve()
        config_path = str(root_path / "memory_os.config.json")

    if config_path:
        os.environ["MEMORY_OS_CONFIG_PATH"] = config_path
    else:
        # Default to current working directory if no root or config given
        config_path = str(Path.cwd() / "memory_os.config.json")
        
    try:
        config = MemoryOSConfig(config_path, space=args.space)
    except ConfigInvalidError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    try:
        code = args.func(args, config)
        sys.stdout.flush()
        return code
    except SchemaVersionError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    except BrokenPipeError:
        # The reader (`| head`) is gone; without this the interpreter fails again while flushing at exit.
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return 141
    except KeyboardInterrupt:
        print("Interrupted", file=sys.stderr)
        return 130

if __name__ == "__main__":
    raise SystemExit(main())
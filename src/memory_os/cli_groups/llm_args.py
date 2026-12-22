"""Argument definitions for the commands in llm_cmds.py."""

import argparse
from typing import Any

from memory_os.cli_groups.llm_cmds import (
    cmd_adapters_audit,
    cmd_budget,
    cmd_compile_prompt,
    cmd_eval,
    cmd_idea,
    cmd_mcp,
    cmd_prompt,
    cmd_provider,
    cmd_route,
    cmd_run,
)


def register_llm_parsers(subparsers: Any) -> None:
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
    eval_export_parser.add_argument("--json", action="store_true", help="Output the result as JSON; progress goes to stderr.")
    eval_export_parser.set_defaults(func=cmd_eval)

    compile_parser = subparsers.add_parser("compile-prompt", help=argparse.SUPPRESS)
    compile_parser.set_defaults(func=cmd_compile_prompt)

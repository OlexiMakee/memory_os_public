"""Argument definitions for the commands in misc_cmds.py."""

import argparse
from typing import Any

from memory_os.core.agents import KNOWN_AGENTS
from memory_os.cli_groups.misc_cmds import (
    cmd_export_skills,
    cmd_giant_scan,
    cmd_pipeline,
    cmd_skills,
)


def register_misc_parsers(subparsers: Any) -> None:
    export_skills_parser = subparsers.add_parser(
        "export-skills",
        help="Export Memory OS write-skills for Claude Code to .claude/skills/ directory.",
    )
    export_skills_parser.add_argument("--json", action="store_true", help="Output the result as JSON; progress goes to stderr.")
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
    pipeline_parser.add_argument("--json", action="store_true", help="Output the result as JSON; progress goes to stderr.")
    pipeline_parser.set_defaults(func=cmd_pipeline)

    giant_scan_parser = subparsers.add_parser("giant-scan", help=argparse.SUPPRESS)
    giant_scan_parser.add_argument("--provider", default="gemini")
    giant_scan_parser.add_argument("--model", default="gemini-2.5-pro")
    giant_scan_parser.add_argument("--force", action="store_true")
    giant_scan_parser.add_argument("--dry-run", action="store_true")
    giant_scan_parser.add_argument("--format", choices={"json", "markdown"}, default="markdown")
    giant_scan_parser.add_argument("--target-dir", default=None)
    giant_scan_parser.set_defaults(func=cmd_giant_scan)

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

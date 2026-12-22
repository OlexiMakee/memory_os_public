"""Argument definitions for the commands in system_cmds.py."""

import argparse
from typing import Any

from memory_os.cli_groups.system_cmds import (
    cmd_audit,
    cmd_check_updates,
    cmd_daemon,
    cmd_doctor,
    cmd_git_commit_safe,
    cmd_init,
    cmd_integrate,
    cmd_monitor,
    cmd_release_check,
    cmd_resources,
    cmd_run_daemon_blocking,
    cmd_storage,
    cmd_switch_space,
    cmd_telemetry,
    cmd_ui,
    cmd_undo,
    cmd_validate,
)


def register_system_parsers(subparsers: Any) -> None:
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

    daemon_parser = subparsers.add_parser("daemon", help=argparse.SUPPRESS)
    daemon_parser.add_argument("daemon_action", choices=["start", "stop", "status", "sync"])
    daemon_parser.add_argument("--log-file")
    daemon_parser.add_argument("--json", action="store_true", help="Output the result as JSON; progress goes to stderr.")
    daemon_parser.set_defaults(func=cmd_daemon)

    monitor_parser = subparsers.add_parser("monitor", help=argparse.SUPPRESS)
    monitor_parser.add_argument("--all", action="store_true")
    monitor_parser.set_defaults(func=cmd_monitor)

    internal_daemon_parser = subparsers.add_parser("_run_daemon_blocking", help=argparse.SUPPRESS)
    internal_daemon_parser.add_argument("log_file")
    internal_daemon_parser.set_defaults(func=cmd_run_daemon_blocking)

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

    resources_compact_parser = resources_subparsers.add_parser("compact", help="Run bounded local resource compaction actions.")
    resources_compact_parser.add_argument("--format", choices={"json", "text"}, default="text")
    resources_compact_parser.add_argument("--dry-run", action="store_true")
    resources_compact_parser.set_defaults(func=cmd_resources)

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

    git_commit_safe_parser = subparsers.add_parser(
        "git-commit-safe",
        help="Stage exactly the given files and commit under a mutex, to avoid sweeping concurrent agents' WIP.",
    )
    git_commit_safe_parser.add_argument("files", nargs="+", help="Files to stage for this commit.")
    git_commit_safe_parser.add_argument("-m", "--message", required=True, help="Commit message.")
    git_commit_safe_parser.add_argument("--json", action="store_true", help="Output the result as JSON; progress goes to stderr.")
    git_commit_safe_parser.set_defaults(func=cmd_git_commit_safe)

    check_updates_parser = subparsers.add_parser(
        "check-updates",
        help="Check the upstream URL for memory_os and read agent contribution rules."
    )
    check_updates_parser.add_argument("--json", action="store_true", help="Output the result as JSON; progress goes to stderr.")
    check_updates_parser.set_defaults(func=cmd_check_updates)

    switch_space_parser = subparsers.add_parser(
        "switch-space",
        help="Switch the background daemon to a different memory space."
    )
    switch_space_parser.add_argument("target_space", help="Name of the space to switch to (e.g. default, user_persona)")
    switch_space_parser.add_argument("--json", action="store_true", help="Output the result as JSON; progress goes to stderr.")
    switch_space_parser.set_defaults(func=cmd_switch_space)

    undo_parser = subparsers.add_parser(
        "undo",
        help="Universal undo command to revert memory events, patch store changes, or git changes for a task.",
    )
    undo_parser.add_argument("--task-id", help="Target task ID to undo.")
    undo_parser.add_argument("--dry-run", action="store_true", help="Perform a dry run without applying changes.")
    undo_parser.add_argument("--json", action="store_true", help="Output result as JSON.")
    undo_parser.set_defaults(func=cmd_undo)

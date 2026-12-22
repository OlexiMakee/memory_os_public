"""Argument definitions for the commands in task_cmds.py."""

import argparse
from typing import Any

from memory_os.cli_groups.task_cmds import (
    cmd_comm,
    cmd_dispatch,
    cmd_handoff,
    cmd_plan,
    cmd_task,
)


def register_task_parsers(subparsers: Any) -> None:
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

"""`memory_os session start|verify|stamp`: resumable, verified agent handoffs (agent_context/state.json)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from memory_os import MemoryOSConfig
from memory_os.toolkit import session_state

STARTUP_CHECKLIST = """Agent startup protocol
1. Locate:   git rev-parse --show-toplevel
2. Read:     AGENTS.md, INDEX.md, README.md, agent_context/CONTEXT.md, agent_context/HANDSHAKE.md
3. Git:      git status --short --branch; git log -1 --oneline
4. Memory:   memory_os search '<task topic>'
5. Verify:   memory_os session verify  (do not trust [x], "done" or "tests passed" until checked)
6. Risk:     0 answer | 1 read-only | 2 small change | 3 architecture/security/data | 4 destructive/external/paid
"""


def _print_report(report: dict[str, Any], fmt: str) -> None:
    if fmt == "json":
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return
    print(f"session: {'ok' if report['ok'] else 'FAIL'}  status={report.get('status')}  branch={report.get('branch')}")
    for e in report["errors"]:
        print(f"  ERROR   {e}")
    for w in report["warnings"]:
        print(f"  warning {w}")
    if report.get("next_action"):
        print(f"  next:   {report['next_action']}")


def _parse_verification(pairs: list[str] | None) -> dict[str, str] | None:
    if not pairs:
        return None
    out: dict[str, str] = {}
    for pair in pairs:
        cmd, sep, result = pair.partition("=")
        if not sep:
            raise ValueError(f"--verification expects 'command=result', got {pair!r}")
        out[cmd.strip()] = result.strip()
    return out


def _stamp(args: argparse.Namespace, root: Path) -> int:
    decisions = [{"question": q, "options": []} for q in (args.decision or [])] or None
    try:
        state = session_state.stamp(
            root, base=args.base, agent=args.agent, status=args.status, risk_level=args.risk,
            active_task=args.task, task_id=args.task_id, next_action=args.next_action,
            verification=_parse_verification(args.verification), blockers=args.blocker,
            human_decisions=decisions, do_not_repeat=args.do_not_repeat,
        )
    except ValueError as exc:
        print(f"session stamp: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(state, indent=2, ensure_ascii=False))
    return 0


def cmd_session(args: argparse.Namespace, config: MemoryOSConfig) -> int:
    root = Path(args.root).resolve() if getattr(args, "root", None) else Path.cwd()
    action = args.session_action
    if action == "stamp":
        return _stamp(args, root)
    if action == "start":
        print(STARTUP_CHECKLIST, file=sys.stderr if args.format == "json" else sys.stdout)
    report = session_state.verify(root, require_update_since=getattr(args, "require_update_since", None),
                                  allow_unreachable=getattr(args, "allow_unreachable", False))
    _print_report(report, getattr(args, "format", "text"))
    if action == "start" or getattr(args, "warn_only", False):
        return 0
    return 0 if report["ok"] else 1


def register_session_parser(subparsers: Any) -> None:
    """Attach `session` with start/verify/stamp to the top-level parser."""
    p = subparsers.add_parser("session", help="Verified, resumable agent handoffs (agent_context/state.json).")
    subs = p.add_subparsers(dest="session_action", required=True)

    start = subs.add_parser("start", help="Print the agent startup protocol and verify the current handoff.")
    start.add_argument("--format", choices=["text", "json"], default="text")
    start.set_defaults(func=cmd_session)

    ver = subs.add_parser("verify", help="Check state.json and HANDSHAKE.md against git; exit 1 on errors.")
    ver.add_argument("--format", choices=["text", "json"], default="text")
    ver.add_argument("--require-update-since", dest="require_update_since", metavar="REF",
                     help="Fail when REF...HEAD changes code but not state.json (CI gate).")
    ver.add_argument("--allow-unreachable", dest="allow_unreachable", action="store_true",
                     help="Squash-merge projects: report a missing/non-ancestor commit as a warning.")
    ver.add_argument("--warn-only", dest="warn_only", action="store_true", help="Always exit 0 (reminder hooks).")
    ver.set_defaults(func=cmd_session)

    st = subs.add_parser("stamp", help="Refresh state.json from git; keeps human fields unless passed.")
    st.add_argument("--base", metavar="REF", help="Collect changed files from REF...HEAD as well as the working tree.")
    st.add_argument("--agent")
    st.add_argument("--status", choices=list(session_state.STATUSES))
    st.add_argument("--risk", type=int, choices=range(5))
    st.add_argument("--task", help="Active task summary.")
    st.add_argument("--task-id", dest="task_id", help="memory_os task kernel id, if any.")
    st.add_argument("--next-action", dest="next_action", help="Exact next command/file and expected result.")
    st.add_argument("--verification", action="append", metavar="CMD=RESULT",
                    help="Repeatable. Use 'not run: <reason>' when a check was skipped.")
    st.add_argument("--blocker", action="append", help="Repeatable.")
    st.add_argument("--decision", action="append", help="Repeatable. A question for the human.")
    st.add_argument("--do-not-repeat", dest="do_not_repeat", action="append", help="Repeatable.")
    st.set_defaults(func=cmd_session)

"""Argument definitions for the commands in standards_cmds.py."""

from typing import Any

from memory_os.cli_groups.standards_cmds import (
    cmd_standards,
)


def register_standards_parsers(subparsers: Any) -> None:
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

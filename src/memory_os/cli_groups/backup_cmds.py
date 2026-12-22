"""`memory_os backup create|verify|restore`."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from memory_os import MemoryOSConfig
from memory_os.modules.backup import BackupError, MemoryBackup


def cmd_backup(args: argparse.Namespace, config: MemoryOSConfig) -> int:
    backup = MemoryBackup(config)
    try:
        if args.backup_action == "create":
            report = backup.create(Path(args.output) if args.output else None)
            text = report["path"]
        elif args.backup_action == "verify":
            report = backup.verify(Path(args.file))
            text = f"ok: {len(report['files'])} file(s), created {report['created_at']}"
        else:
            report = backup.restore(Path(args.file), dry_run=args.dry_run)
            verb = "would restore" if args.dry_run else "restored"
            lines = [f"{verb} {name}" for name in report["restored"]]
            lines += [f"{'would remove' if args.dry_run else 'removed'} {name}" for name in report["removed"]]
            if report["previous_state"]:
                lines.append(f"previous state: {report['previous_state']}")
            text = "\n".join(lines)
    except BackupError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    if report.get("rotated"):
        print(f"removed {len(report['rotated'])} old backup(s), see backup_keep in the config", file=sys.stderr)
    print(json.dumps(report, indent=2, ensure_ascii=False) if args.json else text)
    return 0


def register_backup_parser(subparsers: Any) -> None:
    parser = subparsers.add_parser("backup", help="Back up and restore this project's memory (JSONL graph and SQLite).")
    actions = parser.add_subparsers(dest="backup_action", required=True)

    create = actions.add_parser("create", help="Write a zip with checksums; prints its path.")
    create.add_argument("--output", help="Target file (default: <memory_dir>/backups/memory-<time>.zip, where only the newest backup_keep files stay).")

    verify = actions.add_parser("verify", help="Check a backup without changing anything.")
    verify.add_argument("file")

    restore = actions.add_parser("restore", help="Replace the memory with a backup; the current state is backed up first.")
    restore.add_argument("file")
    restore.add_argument("--dry-run", action="store_true", help="List the files that would change.")

    for action in (create, verify, restore):
        action.add_argument("--json", action="store_true", help="Output result as JSON.")
        action.set_defaults(func=cmd_backup)

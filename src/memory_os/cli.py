#!/usr/bin/env python3
"""Portable Memory OS control CLI for project-local operations."""

from __future__ import annotations

import argparse
import io
import sys
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


from memory_os.cli_groups.backup_cmds import register_backup_parser
from memory_os.cli_groups.graph_args import register_graph_parsers
from memory_os.cli_groups.llm_args import register_llm_parsers
from memory_os.cli_groups.memory_args import register_memory_parsers
from memory_os.cli_groups.misc_args import register_misc_parsers
from memory_os.cli_groups.session_cmds import register_session_parser
from memory_os.cli_groups.spec_args import register_spec_parsers
from memory_os.cli_groups.standards_args import register_standards_parsers
from memory_os.cli_groups.system_args import register_system_parsers
from memory_os.cli_groups.task_args import register_task_parsers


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
from memory_os.core.index_sync import index_is_stale
from memory_os.core.run_context import current_run_id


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
    register_system_parsers(subparsers)
    register_standards_parsers(subparsers)
    register_memory_parsers(subparsers)
    register_spec_parsers(subparsers)
    register_llm_parsers(subparsers)
    register_misc_parsers(subparsers)
    register_graph_parsers(subparsers)
    register_task_parsers(subparsers)
    register_session_parser(subparsers)
    register_backup_parser(subparsers)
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
        current_run_id()
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    try:
        config = MemoryOSConfig(config_path, space=args.space)
    except ConfigInvalidError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    try:
        code = args.func(args, config)
        sys.stdout.flush()
        return code or int(index_is_stale())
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
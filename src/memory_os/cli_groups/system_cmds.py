import argparse
import json
import os
import subprocess
import sys
from datetime import datetime, UTC
from pathlib import Path

from memory_os import MemoryOSConfig, MemoryValidator, MemoryOS
from memory_os.toolkit.auditor import audit, to_markdown


DEFAULT_WORKFLOWS = """# Workflows

Use two explicit workstreams:
- `product`: customer-facing product work.
- `memory_os`: internal shorthand for agent workflow, telemetry, repo analysis, and self-improvement tools.

Naming guard: `memory_os` is the internal command/workflow alias.

Step scale: 1 nano, 2 micro, 3 tiny, 4 little, 5 pretty little, 6 light mid,
7 mid, 8 high mid, 9 mid high, 10 big, 11 large, 12 giant.
"""

DEFAULT_AGENTS_BLOCK = """\n## Memory OS Integration

- **[CR-LANG] (Mandatory):** Keep all code, comments, logs, CLI output, specs, technical docs, handoffs, and commits in 100% telegraphic, token-optimized English. Localized text is allowed in chat replies matching the user's language and in memory entries when needed.
- Run `memory_os search "<topic>"` before making architectural or code changes. It matches words, not meaning: if nothing fits, retry with synonyms, a shorter query or the other language.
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
from .util_cmds import append_if_absent, json_message, print_json, write_if_missing

def _report_actions(args: argparse.Namespace, ok: bool, actions: list[str]) -> int:
    if getattr(args, "json", False):
        print(json.dumps({"ok": ok, "actions": actions}, indent=2, ensure_ascii=False))
    else:
        print("\n".join(actions), file=sys.stdout if ok else sys.stderr)
    return 0 if ok else 1


def cmd_init(args: argparse.Namespace, config: MemoryOSConfig) -> int:
    from memory_os.toolkit.spec_workflow import CONSTITUTION_TEMPLATE

    root = Path(args.root).resolve()
    with_workflows = bool(getattr(args, "with_workflows", False))
    actions: list[str] = []
    if with_workflows:
        write_if_missing(root / "agent_context" / "WORKFLOWS.md", DEFAULT_WORKFLOWS, actions)
    from memory_os.toolkit import session_state

    write_if_missing(root / session_state.HANDSHAKE_REL, session_state.HANDSHAKE_TEMPLATE, actions)
    write_if_missing(
        root / session_state.STATE_REL,
        json.dumps(session_state.default_state(), indent=2) + "\n",
        actions,
    )
    write_if_missing(root / "agent_context" / "development_log.md", "# Development Log\n", actions)
    write_if_missing(
        root / "agent_context" / "CONSTITUTION.md",
        CONSTITUTION_TEMPLATE,
        actions,
    )
    write_if_missing(root / "agent_context" / "task_capsules.jsonl", "", actions)
    write_if_missing(root / "memory" / "nodes.jsonl", "", actions)
    write_if_missing(root / "memory" / "edges.jsonl", "", actions)
    write_if_missing(root / "memory" / "events.jsonl", "", actions)
    write_if_missing(root / "specs" / ".gitkeep", "", actions)
    if with_workflows:
        for filename, content in DEFAULT_WORKFLOW_TOMLS.items():
            write_if_missing(root / "workflows" / filename, content, actions)
    cfg_payload = {
        "version": "0.2",
        "language_policy": "en-telegraphic",
        "created_at": datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
    }
    if with_workflows:
        cfg_payload["workflows"] = ["product", "memory_os"]
        cfg_payload["step_scale"] = "1..12"
    write_if_missing(
        root / "memory_os.config.json",
        json.dumps(cfg_payload, indent=2, sort_keys=True) + "\n",
        actions,
    )
    # doctor treats a missing DB as a critical path error, so init must leave one behind.
    root_config = MemoryOSConfig(config_path=str(root / "memory_os.config.json"))
    if root_config.db_path.exists():
        actions.append(f"exists {root_config.db_path}")
    else:
        MemoryOS(root_config)
        actions.append(f"created {root_config.db_path}")
    from memory_os.toolkit.standards_installer import StandardsInstaller
    # init never touches agent instruction files; integrate does.
    standards_ok, standards_actions = StandardsInstaller(root_config).install(agent_files=False)
    actions.extend(standards_actions)
    append_if_absent(
        root / ".gitignore",
        "# Memory OS runtime state",
        "\n# Memory OS runtime state\n"
        "data/\n"
        "memory/*\n"
        "!memory/nodes.jsonl\n"
        "!memory/edges.jsonl\n"
        "!memory/skills.lock.json\n"
        "agent_context/task_capsules.jsonl\n"
        "agent_context/memory_snapshot.json\n"
        "agent_context/task_events.jsonl\n",
        actions,
    )
    return _report_actions(args, standards_ok, actions)

def cmd_integrate(args: argparse.Namespace, config: MemoryOSConfig) -> int:
    root = Path(args.root).resolve()
    actions: list[str] = []
    append_if_absent(root / "AGENTS.md", "## Memory OS Integration", DEFAULT_AGENTS_BLOCK, actions)
    from memory_os.toolkit.standards_installer import StandardsInstaller
    root_config = MemoryOSConfig(config_path=str(root / "memory_os.config.json"))
    standards_ok, standards_actions = StandardsInstaller(root_config).install()
    actions.extend(standards_actions)
    if getattr(args, "install_git_hooks", False):
        from memory_os.toolkit.git_hooks import install_git_hooks

        success, hook_actions = install_git_hooks(root)
        actions.extend(hook_actions)
        standards_ok = standards_ok and success
    return _report_actions(args, standards_ok, actions)

def cmd_audit(args: argparse.Namespace, config: MemoryOSConfig) -> int:
    report = audit(Path(args.root).resolve())
    if args.format == "json":
        print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print(to_markdown(report))
    return 1 if report["capsule_jsonl_errors"] or report["capsule_validation_errors"] else 0

@json_message
def cmd_switch_space(args: argparse.Namespace, config: MemoryOSConfig) -> int:
    from memory_os.toolkit.daemon_client import DaemonClient

    response = DaemonClient(config.root_dir, config.daemon_port, timeout=5).request(
        "/space",
        method="POST",
        body={"space": args.target_space},
    )
    if response.ok and response.payload.get("status") == "space_switched":
        print(f"[Switched] Daemon space updated to '{args.target_space}'.")
        return 0
    error = response.payload.get("error") or response.error
    if error:
        print(f"Failed to switch daemon space: {error}", file=sys.stderr)
    elif response.status_code:
        print(f"Failed to switch daemon space (HTTP {response.status_code}).", file=sys.stderr)
    else:
        print("Failed to switch daemon space: daemon unreachable.", file=sys.stderr)
    return 1

@json_message
def cmd_check_updates(args: argparse.Namespace, config: MemoryOSConfig) -> int:
    import memory_os
    
    module_path = Path(memory_os.__file__).parent
    has_changes: bool | None = None
    try:
        result = subprocess.run(
            ["git", "status", "--porcelain", str(module_path)],
            capture_output=True, encoding="utf-8", errors="replace", check=True
        )
        has_changes = bool(result.stdout.strip())
    except (subprocess.CalledProcessError, FileNotFoundError):
        # A package installed from a wheel is not in a git checkout.
        print("Note: cannot tell whether memory_os has local modifications (not a git checkout).", file=sys.stderr)

    print("Memory OS Upstream Configuration:")
    print("  URL: https://github.com/OlexiMakee/memory_os_public")
    
    if has_changes:
        print("\n[!] LOCAL MODIFICATIONS DETECTED [!]")
        print("You have made changes to the local memory_os core.")
        print("Before publishing, separate private planning files from public-facing changes.")

    print("\n[AGENT INSTRUCTION]")
    print("Public releases should target the public repository and omit private planning docs.")
    print("Keep DEV_STRATEGY.md, agent_context/IMPORTANT_PROPOSAL.md, and other internal notes on private remotes only.")
    print("Use normal issues, PRs, or agent proposals for public-facing feature and bug-fix work.")
    return 0

def cmd_validate(args: argparse.Namespace, config: MemoryOSConfig) -> int:
    root = config.root_dir
    
    validator = MemoryValidator(config)
    errors = []
    
    errors.extend(validator.validate_file())
    errors.extend(validator.validate_nodes())
    errors.extend(validator.validate_edges())
    errors.extend(validator.validate_events())
    errors.extend(validator.validate_proposals_file())

    if (root / "workflows").is_dir():
        from memory_os.toolkit.workflow_validator import build_report as build_workflow_report
        workflow_report = build_workflow_report(root)
        errors.extend(f"workflows: {error}" for error in workflow_report["errors"])

    if getattr(args, "json", False):
        print(json.dumps({"ok": not errors, "errors": errors}, indent=2, ensure_ascii=False))
        return 1 if errors else 0
    if errors:
        print("\n".join(errors))
        return 1
    print("memory_os validation ok")
    return 0

def cmd_daemon(args: argparse.Namespace, config: MemoryOSConfig) -> int:
    return _daemon_status(args, config) if args.daemon_action == "status" else _control_daemon(args, config)


def _daemon_status(args: argparse.Namespace, config: MemoryOSConfig) -> int:
    from memory_os.core.process import pid_alive
    from memory_os.toolkit.daemon_client import DaemonClient
    root = Path(args.root).resolve()
    pid_file = root / "data" / "daemon.pid"
    status_file = root / "data" / "daemon_status.json"

    response = DaemonClient(root, config.daemon_port).request("/status")
    details: dict = {}
    if response.ok and response.payload:
        source, running, details = "ipc", True, response.payload
        pid = details.get("pid")
    else:
        source, running, pid = "fallback", False, None
        if pid_file.exists():
            try:
                pid = int(pid_file.read_text(encoding="utf-8").strip())
                running = pid_alive(pid)
            except (OSError, ValueError) as exc:
                print(f"Unreadable PID file {pid_file}: {exc}", file=sys.stderr)
        if status_file.exists():
            try:
                details = json.loads(status_file.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                print(f"Could not read status file: {exc}", file=sys.stderr)

    if args.json:
        print_json({"ok": running, "running": running, "pid": pid, "source": source, "details": details})
        return 0 if running else 1

    print(f"Daemon is RUNNING (PID {pid})" if running else "Daemon is STOPPED")
    if details:
        print(f"\nDaemon Details ({'via IPC' if source == 'ipc' else 'fallback'}):")
        print(f"  Last Activity : {details.get('last_activity_time', 'N/A')}")
        print(f"  Last Ingestion: {details.get('last_ingestion_time', 'N/A')}")
        if details.get("last_ingestion_error"):
            print(f"  Last Ingestion Error: {details['last_ingestion_error']} "
                  f"(at {details.get('last_ingestion_error_time', 'N/A')})")
        print(f"  Watched File  : {details.get('config', {}).get('transcript_path', 'N/A')}")
        if source == "ipc":
            print(f"  IPC Port      : {details.get('config', {}).get('daemon_port', 'N/A')}")
    return 0 if running else 1


@json_message
def _control_daemon(args: argparse.Namespace, config: MemoryOSConfig) -> int:
    import subprocess
    import signal
    import time
    from memory_os.core.process import pid_alive
    from memory_os.toolkit.daemon_client import DaemonClient
    root = Path(args.root).resolve()
    data_dir = root / "data"
    pid_file = data_dir / "daemon.pid"
    
    daemon_client = DaemonClient(root, config.daemon_port)


    if args.daemon_action == "start":
        if pid_file.exists():
            try:
                pid = int(pid_file.read_text(encoding="utf-8").strip())
            except ValueError:
                pid = 0
            if pid_alive(pid):
                print(f"Daemon is already running (PID {pid}).")
                return 1
            print("Removing stale PID file and restarting...")
            pid_file.unlink(missing_ok=True)
            
        transcript_path = args.log_file or str(root / "agent_context" / "transcript.jsonl")
        
        command = [sys.executable, "-m", "memory_os", "--root", str(root), "_run_daemon_blocking", str(transcript_path)]
        popen_kwargs: dict = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
        if sys.platform == "win32":
            popen_kwargs["creationflags"] = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            popen_kwargs["start_new_session"] = True
        process = subprocess.Popen(command, **popen_kwargs)
        print(f"Daemon started with PID {process.pid}. Run 'python -m memory_os monitor' to view logs.")
        return 0
        
    elif args.daemon_action == "stop":
        pid: int | None = None
        if pid_file.exists():
            try:
                pid = int(pid_file.read_text().strip())
            except (OSError, ValueError):
                pid = None

        def wait_for_exit(target_pid: int, timeout: float) -> bool:
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                if not pid_alive(target_pid):
                    return True
                time.sleep(0.1)
            return False

        response = daemon_client.request("/stop", method="POST")
        res = response.payload if response.ok else None
        if res and res.get("status") == "stopping":
            if pid is None or wait_for_exit(pid, 5.0):
                print("Daemon stopped gracefully via IPC.")
                return 0
            os.kill(pid, signal.SIGTERM)
            if wait_for_exit(pid, 5.0):
                print(f"Daemon required SIGTERM after IPC shutdown (PID {pid}).")
                return 0
            if sys.platform != "win32":
                os.kill(pid, signal.SIGKILL)
                if wait_for_exit(pid, 2.0):
                    pid_file.unlink(missing_ok=True)
                    print(f"Daemon required SIGKILL after blocked shutdown (PID {pid}).")
                    return 0
            print(f"Daemon did not stop (PID {pid}).", file=sys.stderr)
            return 1
            
        if not pid_file.exists():
            print("Daemon is not running.")
            return 1
        if pid is None:
            print("Daemon PID file is invalid.", file=sys.stderr)
            return 1
        try:
            os.kill(pid, signal.SIGTERM)
            if wait_for_exit(pid, 5.0):
                print(f"Daemon stopped after SIGTERM (PID {pid}).")
                return 0
            if sys.platform == "win32":
                pid_file.unlink(missing_ok=True)
                print(f"Daemon did not confirm exit after SIGTERM (PID {pid}).", file=sys.stderr)
                return 1
            os.kill(pid, signal.SIGKILL)
            if wait_for_exit(pid, 2.0):
                pid_file.unlink(missing_ok=True)
                print(f"Daemon required SIGKILL after blocked shutdown (PID {pid}).")
                return 0
            print(f"Daemon did not stop (PID {pid}).", file=sys.stderr)
            return 1
        except ProcessLookupError:
            print("Process not found, cleaning up stale PID file.")
            pid_file.unlink(missing_ok=True)
            return 0
        
    elif args.daemon_action == "sync":
        response = daemon_client.request("/sync", method="POST")
        res = response.payload if response.ok else None
        if res and res.get("status") == "sync_triggered":
            print("Daemon sync triggered successfully via IPC.")
            return 0
        print("Could not contact daemon via IPC. Is the daemon running?")
        return 1
    return 0





def cmd_run_daemon_blocking(args: argparse.Namespace, config: MemoryOSConfig) -> int:
    from memory_os.toolkit.daemon import MemoryDaemon
    root = Path(args.root).resolve()
    transcript_path = Path(args.log_file).resolve()
    daemon = MemoryDaemon(config, transcript_path)
    daemon.run()
    return 0

def cmd_monitor(args: argparse.Namespace, config: MemoryOSConfig) -> int:
    import time
    root = Path(args.root).resolve()
    log_file = root / "data" / "daemon.log"
    
    if not log_file.exists():
        print(f"Log file {log_file} does not exist yet. Is the daemon running?")
        return 1
        
    print(f"Tailing {log_file}... (Press Ctrl+C to stop)")
    with open(log_file, encoding="utf-8") as f:
        if not getattr(args, 'all', False):
            f.seek(0, 2)
        try:
            while True:
                line = f.readline()
                if not line:
                    time.sleep(0.5)
                    continue
                print(line, end="")
        except KeyboardInterrupt:
            print("\nMonitor stopped.")
    return 0

def cmd_ui(args: argparse.Namespace, config: MemoryOSConfig) -> int:
    from memory_os.ui import run_ui_server
    run_ui_server(config, port=args.port)
    return 0

def cmd_resources(args: argparse.Namespace, config: MemoryOSConfig) -> int:
    from memory_os.core.disk_guard import DiskGuard
    from memory_os.core.write_budget import ArtifactWriteBudget

    guard = DiskGuard(config)
    write_budget = ArtifactWriteBudget(config)
    action = getattr(args, "resources_action", None) or "snapshot"

    if action == "compact":
        result = guard.compact(dry_run=args.dry_run)
        if args.format == "json":
            print(json.dumps(result, indent=2))
        else:
            print("=== Memory OS Resource Compact" + (" (dry-run)" if args.dry_run else "") + " ===\n")
            patch_archive = result["patch_archive"]
            print(f"  Patch archive  : {'OK' if patch_archive.get('ok') else 'FAILED'}")
            if patch_archive.get("archived_records"):
                print(f"  Archived patch rows : {patch_archive['archived_records']}")
            elif patch_archive.get("detail"):
                print(f"  Detail         : {patch_archive.get('detail')}")
            print(f"  Resource level : {result['snapshot']['level'].upper()}")
        return 0 if result.get("ok") else 1

    snap = guard.snapshot()
    write_status = write_budget.status()

    if args.format == "json":
        result = snap.to_dict()
        result["write_budget"] = write_status.to_dict()
        print(json.dumps(result, indent=2))
    else:
        print("=== Memory OS Resources ===\n")
        print(f"  Free disk space    : {snap.free_disk_mb:,.1f} MB" + ("  [!] below min_free_disk_mb" if snap.low_disk else ""))
        print(f"  SQLite DB          : {snap.sqlite.db_mb} MB" + ("  [!] exceeds max_sqlite_db_mb" if snap.sqlite.exceeds_max_db else ""))
        print(f"  SQLite WAL         : {snap.sqlite.wal_mb} MB" + ("  [!] exceeds max_sqlite_wal_mb" if snap.sqlite.exceeds_max_wal else ""))
        print(f"  SQLite SHM         : {snap.sqlite.shm_mb} MB")
        print(f"  JSONL source files : {snap.jsonl_total_mb} MB" + ("  [!] exceeds max_jsonl_total_mb" if snap.exceeds_max_jsonl else ""))
        print(f"  Events log         : {snap.events_jsonl_mb} MB / {snap.events_soft_limit_mb} MB soft limit" + ("  [!] archive rotation advised" if snap.events_soft_limit_exceeded else ""))
        if snap.events_soft_limit_exceeded:
            print("  Advisory           : events.jsonl is the audit source of truth; plan explicit archive rotation, do not prune it silently.")
        print(f"  Patch audit log    : {snap.patches_jsonl_mb} MB / {snap.patches_soft_limit_mb} MB soft limit" + ("  [!] archive compaction advised" if snap.patches_soft_limit_exceeded else ""))
        if snap.patches_soft_limit_exceeded:
            print("  Advisory           : patches.jsonl keeps the patch audit trail; use 'memory_os resources compact' to archive superseded patch states while keeping the latest state per patch hot.")
        growth = f"{snap.growth_mb_per_hour} MB/hr" if snap.growth_mb_per_hour is not None else "n/a (no prior snapshot)"
        print(f"  Growth rate        : {growth}" + ("  [!] exceeds max_observed_growth_mb_per_hour" if snap.growth_alert else ""))
        write_flag = "  [!] over cap" if not write_status.ok else ""
        print(f"  Agent artifacts    : {write_status.agent_context_mb} MB / {write_status.max_agent_context_mb} MB, {write_status.agent_context_files}/{write_status.max_agent_context_files} files{write_flag}")
        print(f"\nResource level: {snap.level.upper()}")

    return 1 if snap.level == "hot" or not write_status.ok else 0

def cmd_storage(args: argparse.Namespace, config: MemoryOSConfig) -> int:
    from memory_os.core.storage_tier import StorageTierAdvisor

    assessment = StorageTierAdvisor(config).assess()
    if args.format == "json":
        print(json.dumps(assessment.to_dict(), indent=2))
    else:
        print(f"Recommended tier: {assessment.tier}")
        for reason in assessment.reasons:
            print(f"  - {reason}")
        print("\nSignals:")
        for key, value in assessment.signals.items():
            print(f"  {key}: {value}")
    return 0

def cmd_telemetry(args: argparse.Namespace, config: MemoryOSConfig) -> int:
    from memory_os.core.telemetry_policy import TelemetryPolicy

    db = MemoryOS(config)
    policy = TelemetryPolicy(config, db_path=db.db_path)
    conn = db.get_connection()
    try:
        if args.telemetry_action == "audit":
            report = policy.audit(conn)
            if args.format == "json":
                print(json.dumps(report, indent=2))
            else:
                print("=== Telemetry Audit ===\n")
                db_flag = "  [!] OVER CAP" if report["db_over_cap"] else ("  [!] approaching cap" if report["db_warn_cap"] else "")
                print(f"  Enabled   : {report['enabled']}")
                print(f"  DB size   : {report['db_mb']} MB / {report['max_db_mb']} MB cap{db_flag}")
                print(f"  Retention : {report['retention_days']} days\n")
                for t in report["tables"]:
                    flag = "  [!] OVER CAP" if t["over_cap"] else ("  [!] approaching cap" if t["warn_cap"] else "")
                    print(f"  {t['table']:<24}: {t['row_count']}/{t['max_rows']} rows{flag}")
            return 1 if (report["db_over_cap"] or any(t["over_cap"] for t in report["tables"])) else 0

        # prune
        results = {}
        for table in ("memory_os_telemetry", "memory_os_performance"):
            if args.dry_run:
                budget = policy.table_budget(conn, table)
                results[table] = {
                    "over_cap": budget.over_cap,
                    "row_count": budget.row_count,
                    "max_rows": budget.max_rows,
                    "dry_run": True,
                }
            else:
                results[table] = policy.prune(conn, table)
        if args.format == "json":
            print(json.dumps(results, indent=2))
        else:
            print("=== Telemetry Prune" + (" (dry-run)" if args.dry_run else "") + " ===\n")
            for table, r in results.items():
                print(f"  {table}: {r}")
        return 0
    finally:
        conn.close()

@json_message
def cmd_git_commit_safe(args: argparse.Namespace, config: MemoryOSConfig) -> int:
    from memory_os.toolkit.git_commit_safe import GitCommitSafeError, safe_commit

    try:
        output = safe_commit(config.root_dir, args.files, args.message)
    except GitCommitSafeError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    print(output)
    return 0

def cmd_release_check(args: argparse.Namespace, config: MemoryOSConfig) -> int:
    from memory_os.toolkit.release_check import ReleaseChecker

    try:
        result = ReleaseChecker(config).run(target=args.target)
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    if args.format == "json":
        print(json.dumps(result, indent=2))
    else:
        print(f"=== Memory OS Release Check ({result['target']}) ===\n")
        for check in result["checks"]:
            status = "OK" if check["ok"] else ("WARN" if check["severity"] == "warning" else "FAIL")
            print(f"  [{status}] {check['name']}: {check['detail']}")
        print(f"\nResult: {'OK' if result['ok'] else 'FAILED'}")
    return 0 if result["ok"] else 1


def cmd_doctor(args: argparse.Namespace, config: MemoryOSConfig) -> int:
    from memory_os.toolkit.doctor import DoctorService, render_doctor_text

    report = DoctorService(config).run()
    if getattr(args, "format", "text") == "json":
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        print(render_doctor_text(report))
    return 0 if report["ok"] else 1




def cmd_undo(args: argparse.Namespace, config: MemoryOSConfig) -> int:
    from memory_os.modules.undo_service import UndoService

    task_id = getattr(args, "task_id", None)
    dry_run = getattr(args, "dry_run", False)
    use_json = getattr(args, "json", False)

    service = UndoService(config)
    result = service.undo(task_id=task_id, dry_run=dry_run)

    if use_json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        if result.get("ok"):
            prefix = "[DRY RUN] " if dry_run else ""
            t_id = result.get("task_id") or "latest"
            print(f"✨ {prefix}Undo completed for task: {t_id}")
            patches = result.get("patches_rolled_back") or []
            if patches:
                print(f"  • Patches rolled back ({len(patches)}): {', '.join(patches)}")
            if result.get("git_reverted"):
                print("  • Git changes reverted successfully.")
            elif result.get("git_error"):
                print(f"  • Files were not reverted: {result['git_error']}", file=sys.stderr)
            elif result.get("reverted_files"):
                print(f"  • Reverted files ({len(result['reverted_files'])}): {', '.join(result['reverted_files'])}")
        else:
            print(f"❌ Undo failed: {result.get('error', 'Unknown error')}", file=sys.stderr)

    return 0 if result.get("ok") else 1


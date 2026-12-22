"""Agent session continuity: a machine-readable handoff (agent_context/state.json) verified against git.

A new agent must resume from repository state alone, so handoff claims are checked, not trusted:
the recorded commit must exist and be an ancestor of HEAD, listed files must exist, and the
human-readable HANDSHAKE.md must carry the required sections and agree with state.json.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from memory_os.core.file_lock import locked_file

SCHEMA_VERSION = 1
STATE_REL = "agent_context/state.json"
HANDSHAKE_REL = "agent_context/HANDSHAKE.md"
STATUSES = ("completed", "in_progress", "blocked")
REQUIRED_SECTIONS = ("Status", "Branch", "Task", "Completed", "Verification", "Blockers",
                     "Human Decisions", "Exact Next Action")
BANNED_PHRASES = ("should work", "probably fixed", "looks good", "seems fine", "tests seem")
# A ticked handoff item is evidenced by a PR (#12), a backticked path/command, a commit sha, or a file path.
EVIDENCE_RE = re.compile(r"#\d+|`[^`]+`|\b[0-9a-f]{7,40}\b|[\w.-]+/[\w./-]+")
# Paths whose change alone does not require a new handoff (the handoff itself, memory, prose).
NON_CODE_PREFIXES = ("agent_context/", "memory/")
NON_CODE_SUFFIXES = (".md",)

HANDSHAKE_TEMPLATE = """# Handoff

## Status
- in_progress

## Branch
- name: `main`
- last commit: `<sha>`

## Task
- goal: <one line>

## Completed
- [x] <item> (evidence: `path`, #PR, or commit)

## Changed Files
- `path`: purpose

## Verification
- `command`: result (or `not run: reason`)

## Known Risks
- none

## Blockers
- none

## Human Decisions
- none

## Exact Next Action
- `command or file`: expected result

## Do Not Repeat
- none
"""


def _now() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _git(root: Path, *args: str, strip: bool = True) -> tuple[int, str]:
    try:
        proc = subprocess.run(["git", *args], cwd=root, capture_output=True, encoding="utf-8", errors="replace", check=False)
    except OSError as exc:
        return 127, str(exc)
    return proc.returncode, proc.stdout.strip() if strip else proc.stdout


def _prefix(root: Path) -> str:
    """Project path inside the repository ('' at the top level); git reports paths from the top level."""
    rc, out = _git(root, "rev-parse", "--show-prefix")
    return out if rc == 0 else ""


def _porcelain(root: Path) -> list[tuple[str, str]]:
    """(XY status, project-relative path) from `git status --porcelain -z` (-z keeps odd paths intact)."""
    prefix = _prefix(root)
    rc, out = _git(root, "status", "--porcelain", "-z", "--untracked-files=all", "--", ".", strip=False)
    entries, items = [], out.split("\0") if rc == 0 else []
    i = 0
    while i < len(items):
        item = items[i]
        if len(item) > 3 and item[3:].startswith(prefix) and item[3:] != prefix:
            entries.append((item[:2], item[3:][len(prefix):]))
            if item[0] in "RC":  # rename/copy: the next field is the source path
                i += 1
        i += 1
    return entries


def default_state() -> dict[str, Any]:
    """An empty, schema-valid state for a freshly initialised project."""
    return {
        "schema_version": SCHEMA_VERSION, "updated_at": _now(), "agent": "", "branch": "",
        "last_verified_commit": None, "active_task": "", "task_id": None, "status": "in_progress",
        "risk_level": 0, "next_action": "", "changed_files": [], "verification": {},
        "blockers": [], "human_decisions": [], "do_not_repeat": [],
    }


def load_state(root: Path) -> dict[str, Any] | None:
    path = root / STATE_REL
    if not path.is_file():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("state.json must hold a JSON object")
    return data


def _type_errors(state: dict[str, Any]) -> list[str]:
    expected: dict[str, type | tuple[type, ...]] = {
        "schema_version": int, "updated_at": str, "agent": str, "branch": str,
        "last_verified_commit": (str, type(None)), "active_task": str, "task_id": (str, type(None)),
        "status": str, "risk_level": int, "next_action": str, "changed_files": list,
        "verification": dict, "blockers": list, "human_decisions": list, "do_not_repeat": list,
    }
    errors = [f"state.{k}: missing" for k in expected if k not in state]
    errors += [f"state.{k}: expected {t}" for k, t in expected.items()
               if k in state and not isinstance(state[k], t)]
    return errors


def schema_errors(state: dict[str, Any]) -> list[str]:
    """Structural problems in a state dict; empty when valid."""
    errors = _type_errors(state)
    if errors:
        return errors
    if state["schema_version"] != SCHEMA_VERSION:
        errors.append(f"state.schema_version: {state['schema_version']} != {SCHEMA_VERSION}")
    if state["status"] not in STATUSES:
        errors.append(f"state.status: {state['status']!r} not in {STATUSES}")
    if not 0 <= state["risk_level"] <= 4:
        errors.append("state.risk_level: must be 0..4")
    if state["status"] == "completed" and state["blockers"]:
        errors.append("state.status: 'completed' while blockers are listed")
    for cmd, result in state["verification"].items():
        if not str(result).strip():
            errors.append(f"state.verification[{cmd!r}]: no result (write 'not run: <reason>')")
    for item in state["changed_files"]:
        if not isinstance(item, dict) or not isinstance(item.get("path"), str):
            errors.append("state.changed_files: items must be {path, status}")
    for item in state["human_decisions"]:
        if not isinstance(item, dict) or not item.get("question"):
            errors.append("state.human_decisions: items must be {question, options}")
    return errors


def _sections(text: str) -> dict[str, str]:
    parts = re.split(r"^##\s+(.+?)\s*$", text, flags=re.MULTILINE)
    return {parts[i].strip(): parts[i + 1] for i in range(1, len(parts) - 1, 2)}


def handshake_findings(root: Path, state: dict[str, Any]) -> tuple[list[str], list[str]]:
    """(errors, warnings) for HANDSHAKE.md against the required structure and state.json."""
    path = root / HANDSHAKE_REL
    if not path.is_file():
        return [f"{HANDSHAKE_REL}: missing"], []
    text = path.read_text(encoding="utf-8")
    sections = _sections(text)
    errors = [f"{HANDSHAKE_REL}: missing section '## {s}'" for s in REQUIRED_SECTIONS if s not in sections]
    m = re.search(r"name:\s*`?([^`\s]+)`?", sections.get("Branch", ""))
    if m and state.get("branch") and m.group(1) != state["branch"]:
        errors.append(f"{HANDSHAKE_REL}: branch {m.group(1)!r} contradicts state.branch {state['branch']!r}")
    low = text.lower()
    warnings = [f"{HANDSHAKE_REL}: unverified phrase {p!r}" for p in BANNED_PHRASES if p in low]
    for line in sections.get("Completed", "").splitlines():
        if re.match(r"\s*- \[x\]", line) and not EVIDENCE_RE.search(line):
            warnings.append(f"{HANDSHAKE_REL}: ticked item without evidence: {line.strip()[:80]}")
    return errors, warnings


def _commit_findings(root: Path, state: dict[str, Any], *, allow_unreachable: bool) -> tuple[list[str], list[str]]:
    commit = state.get("last_verified_commit")
    if not commit:
        has_head = _git(root, "rev-parse", "--verify", "HEAD")[0] == 0
        return (["state.last_verified_commit: empty but the repository has commits"] if has_head else []), []
    # Squash-merge projects lose branch commits; they opt into warnings instead of errors.
    problem = None
    if _git(root, "cat-file", "-e", f"{commit}^{{commit}}")[0] != 0:
        problem = f"state.last_verified_commit: {commit} not found in history"
    elif _git(root, "merge-base", "--is-ancestor", commit, "HEAD")[0] != 0:
        problem = f"state.last_verified_commit: {commit} is not an ancestor of HEAD"
    if problem:
        return ([], [problem]) if allow_unreachable else ([problem], [])
    rc, count = _git(root, "rev-list", "--count", f"{commit}..HEAD")
    behind = int(count) if rc == 0 and count.isdigit() else 0
    return [], ([f"{behind} commit(s) since state.last_verified_commit"] if behind else [])


def git_findings(root: Path, state: dict[str, Any], *, allow_unreachable: bool = False) -> tuple[list[str], list[str]]:
    """(errors, warnings) for state.json claims checked against the git repository."""
    errors, warnings = _commit_findings(root, state, allow_unreachable=allow_unreachable)
    rc, branch = _git(root, "rev-parse", "--abbrev-ref", "HEAD")
    if rc == 0 and state.get("branch") and branch not in ("HEAD", state["branch"]):
        warnings.append(f"state.branch {state['branch']!r} differs from current branch {branch!r} (handoff from another branch)")
    for item in state.get("changed_files") or []:
        if isinstance(item, dict) and item.get("status") != "D" and not (root / str(item.get("path"))).exists():
            errors.append(f"state.changed_files: {item.get('path')} does not exist (mark deleted files status 'D')")
    if _porcelain(root):
        warnings.append("working tree has uncommitted changes")
    return errors, warnings


def _is_code(path: str) -> bool:
    return not path.startswith(NON_CODE_PREFIXES) and not path.endswith(NON_CODE_SUFFIXES)


def update_gate_errors(root: Path, base: str) -> list[str]:
    """Error when base...HEAD changes code but not state.json (every session must leave a resumable state)."""
    rc, out = _git(root, "diff", "--relative", "--name-only", f"{base}...HEAD")
    if rc != 0:
        return [f"cannot diff against {base!r}: {out or 'unknown ref'} (CI needs fetch-depth: 0)"]
    changed = [p for p in out.splitlines() if p]
    if any(_is_code(p) for p in changed) and STATE_REL not in changed:
        return [f"code changed since {base} but {STATE_REL} was not updated (run: memory_os session stamp)"]
    return []


def verify(root: Path, *, require_update_since: str | None = None, allow_unreachable: bool = False) -> dict[str, Any]:
    """Check the handoff; `ok` is False when any error exists. Warnings never fail."""
    try:
        state = load_state(root)
    except (ValueError, json.JSONDecodeError) as exc:
        return {"ok": False, "errors": [f"{STATE_REL}: invalid JSON ({exc})"], "warnings": []}
    if state is None:
        return {"ok": False, "errors": [f"{STATE_REL}: missing (run: memory_os session stamp)"], "warnings": []}
    errors, warnings = schema_errors(state), []
    if not errors:
        for found_e, found_w in (git_findings(root, state, allow_unreachable=allow_unreachable),
                                 handshake_findings(root, state)):
            errors += found_e
            warnings += found_w
    if require_update_since:
        errors += update_gate_errors(root, require_update_since)
    return {"ok": not errors, "errors": errors, "warnings": warnings,
            "branch": state.get("branch"), "next_action": state.get("next_action"), "status": state.get("status")}


def _changed_files(root: Path, base: str | None) -> list[dict[str, str]]:
    entries: dict[str, str] = {}
    if base:
        rc, out = _git(root, "diff", "--relative", "--name-status", f"{base}...HEAD")
        for line in out.splitlines() if rc == 0 else []:
            parts = line.split("\t")
            entries[parts[-1]] = parts[0][:1]
    for xy, path in _porcelain(root):
        code = xy.strip()
        entries[path] = "A" if code == "??" else (code[:1] or "M")
    return [{"path": p, "status": s} for p, s in sorted(entries.items()) if p != STATE_REL]


def write_state(root: Path, state: dict[str, Any]) -> Path:
    """Atomic, locked write: a crash or a concurrent agent never leaves a half-written state.json."""
    path = root / STATE_REL
    path.parent.mkdir(parents=True, exist_ok=True)
    # The lock lives outside the repository so it never shows up as a changed file.
    digest = hashlib.sha256(str(path.resolve()).encode()).hexdigest()[:16]
    lock_path = Path(tempfile.gettempdir()) / f"memory_os-state-{digest}.lock"
    with open(lock_path, "a+", encoding="utf-8") as lock, locked_file(lock):
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".state.", suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(state, indent=2, ensure_ascii=False) + "\n")
        os.replace(tmp, path)
    return path


def stamp(root: Path, *, base: str | None = None, **fields: Any) -> dict[str, Any]:
    """Refresh git-derived fields; keep human-written fields unless explicitly passed (None = keep)."""
    try:
        state = load_state(root) or default_state()
    except (ValueError, json.JSONDecodeError):
        state = default_state()
    state = {**default_state(), **state}
    rc_b, branch = _git(root, "rev-parse", "--abbrev-ref", "HEAD")
    rc_h, head = _git(root, "rev-parse", "HEAD")
    # Detached HEAD (CI checkouts) has no branch name; keep the recorded one.
    if rc_b != 0 or branch == "HEAD":
        branch = str(state.get("branch") or "")
    state.update(branch=branch, last_verified_commit=head if rc_h == 0 else None,
                 changed_files=_changed_files(root, base), updated_at=_now())
    state.update({k: v for k, v in fields.items() if v is not None})
    problems = schema_errors(state)
    if problems:
        raise ValueError("; ".join(problems))
    write_state(root, state)
    return state

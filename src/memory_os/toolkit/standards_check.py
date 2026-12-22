"""Deterministic subset of the engineering standards, applied to changed lines only.

Old debt never blocks a commit: a finding counts when its code overlaps a changed line.
Everything that needs judgement stays in the checklist and is not reported here.
"""

from __future__ import annotations

import ast
import re
import subprocess
from collections import defaultdict
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from memory_os.core.exceptions import MemoryOSError
from memory_os.core.security_scan import is_sensitive_env_path
from memory_os.toolkit.skeptic_audit import audit_python_source, source_without_tests

# rule -> checklist item id
RULE_ITEMS = {
    "syntax-error": "20.3",
    "silent-except": "22.10",
    "risky-exec": "23.8",
    "debug-leftover": "18.12",
    "empty-test": "17.1",
    "stub-body": "20.1",
    "source-without-tests": "18.10",
    "implicit-encoding": "23.5",
    "signal-zero-probe": "23.7",
    "non-portable-file-name": "23.11",
    "case-collision": "23.11",
    "secret-file": "13.2",
}

_SUPPRESS = re.compile(r"standards: allow ([a-z-]+)")
_HUNK = re.compile(r"^@@ -\S+ \+(\d+)(?:,(\d+))? @@", re.MULTILINE)
_WINDOWS_INVALID = re.compile(r'[<>:"|?*\\\x00-\x1f]|[. ]$')
_WINDOWS_RESERVED = re.compile(r"^(con|prn|aux|nul|com[1-9]|lpt[1-9])(\.|$)", re.IGNORECASE)
_SUBPROCESS_CALLS = {"run", "Popen", "check_output"}


class StandardsCheckError(MemoryOSError):
    """The check could not run (bad ref, not a git repository, bad config)."""


@dataclass(frozen=True)
class Finding:
    rule: str
    severity: str  # error | warning
    file: str
    line: int
    message: str

    def to_dict(self) -> dict[str, Any]:
        return {"rule": self.rule, "item": RULE_ITEMS[self.rule], "severity": self.severity,
                "file": self.file, "line": self.line, "message": self.message}


class ChangeSet:
    """Changed files, their changed lines and their content for one comparison mode."""

    def __init__(self, root: Path, staged: bool = False, base: str | None = None, everything: bool = False):
        self.root = root
        self._everything = everything
        self._content_ref: str | None = None  # None: working tree; "": index; "HEAD": commit
        if staged:
            self._diff_args, self._content_ref = ["--cached"], ""
        elif base:
            self._git("rev-parse", "--verify", "--quiet", f"{base}^{{commit}}",
                      error=f"unknown base '{base}'; in CI fetch full history (fetch-depth: 0)")
            self._diff_args, self._content_ref = [f"{base}...HEAD"], "HEAD"
        else:
            self._diff_args = ["HEAD"]
            if not self._git("rev-list", "--all", "--max-count=1").strip():
                self._everything = True  # nothing committed yet, so there is nothing to compare with
        self.tracked = self._names("ls-files", "-z")
        self._untracked: set[str] = set()
        if self._everything:
            self.files, self._new = self.tracked, set(self.tracked)
        else:
            self._new = set(self._names("diff", *self._diff_args, "--name-only", "-z", "--diff-filter=ACR"))
            self.files = self._names("diff", *self._diff_args, "--name-only", "-z", "--diff-filter=ACMR")
            if not staged and not base:
                untracked = self._names("ls-files", "-z", "--others", "--exclude-standard")
                self._untracked = set(untracked)
                self._new |= set(untracked)
                self.files = sorted({*self.files, *untracked})
                self.tracked = sorted({*self.tracked, *untracked})
        self._renamed_from = {} if self._everything else self._renames()

    def _git(self, *args: str, error: str = "") -> bytes:
        try:
            result = subprocess.run(["git", *args], cwd=self.root, capture_output=True, timeout=60)
        except (OSError, subprocess.SubprocessError) as exc:
            raise StandardsCheckError(f"git failed: {exc}") from exc
        if result.returncode:
            detail = result.stderr.decode("utf-8", errors="replace").strip()
            raise StandardsCheckError(error or f"git {args[0]} failed: {detail}")
        return result.stdout

    def _names(self, *args: str) -> list[str]:
        # --relative / ls-files keep names relative to root when the project is a subdirectory.
        extra = ["--relative"] if args[0] == "diff" else []
        out = self._git(args[0], *extra, *args[1:])
        return sorted({n for n in out.decode("utf-8", errors="replace").split("\0") if n})

    def _renames(self) -> dict[str, str]:
        out = self._git("diff", *self._diff_args, "-M", "--relative", "--name-status", "-z", "--diff-filter=R")
        # Records are status, old path, new path.
        fields = out.decode("utf-8", errors="replace").split("\0")
        return dict(zip(fields[2::3], fields[1::3]))

    def is_new(self, path: str) -> bool:
        return path in self._new

    def read(self, path: str) -> str:
        if self._content_ref is None:
            file = self.root / path
            return file.read_text(encoding="utf-8", errors="replace") if file.is_file() else ""
        return self._git("show", f"{self._content_ref}:./{path}").decode("utf-8", errors="replace")

    def changed_lines(self, path: str) -> set[int] | None:
        """Changed line numbers; None means the whole file is new."""
        if self._everything or path in self._untracked:
            return None
        # Without the old path in the pathspec git reports a renamed file as entirely new.
        paths = [self._renamed_from[path], path] if path in self._renamed_from else [path]
        diff = self._git("diff", *self._diff_args, "-M", "-U0", "--no-color", "--no-ext-diff", "--relative", "--", *paths)
        lines: set[int] = set()
        for match in _HUNK.finditer(diff.decode("utf-8", errors="replace")):
            start, count = int(match.group(1)), int(match.group(2) or 1)
            lines.update(range(start, start + count))
        return lines


def _keyword(call: ast.Call, name: str) -> ast.expr | None:
    return next((k.value for k in call.keywords if k.arg == name), None)


def _is_true(value: ast.expr | None) -> bool:
    return isinstance(value, ast.Constant) and value.value is True


def _portability_problem(call: ast.Call) -> tuple[str, str] | None:
    """(rule, message) for one call, or None. A **kwargs call is skipped: its options are unknown."""
    if any(k.arg is None for k in call.keywords):
        return None
    func = call.func
    has_encoding = _keyword(call, "encoding") is not None
    if isinstance(func, ast.Name) and func.id == "open" and not has_encoding and len(call.args) < 4:
        mode = call.args[1] if len(call.args) > 1 else _keyword(call, "mode")
        if mode is None or (isinstance(mode, ast.Constant) and "b" not in str(mode.value)):
            return "implicit-encoding", "open() in text mode without encoding='utf-8'"
    if not isinstance(func, ast.Attribute):
        return None
    if func.attr == "read_text" and not has_encoding and not call.args:
        return "implicit-encoding", "read_text() without encoding='utf-8'"
    if func.attr == "write_text" and not has_encoding and len(call.args) == 1:
        return "implicit-encoding", "write_text() without encoding='utf-8'"
    owner = func.value.id if isinstance(func.value, ast.Name) else ""
    if owner == "subprocess" and func.attr in _SUBPROCESS_CALLS and not has_encoding:
        if _is_true(_keyword(call, "text")) or _is_true(_keyword(call, "universal_newlines")):
            return "implicit-encoding", f"subprocess.{func.attr}() text output without encoding='utf-8'"
    if owner == "os" and func.attr == "kill" and len(call.args) == 2:
        sig = call.args[1]
        if isinstance(sig, ast.Constant) and sig.value == 0:
            return "signal-zero-probe", "os.kill(pid, 0) sends Ctrl+C on Windows instead of probing the process"
    return None


def _python_findings(source: str, path: str) -> Iterator[tuple[Finding, int]]:
    """Yield (finding, last line of the offending code)."""
    for item in audit_python_source(source, path):
        yield Finding(item.rule, item.severity, path, item.line, item.message), max(item.line, item.end_line)
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return  # already reported as syntax-error
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and (problem := _portability_problem(node)):
            yield Finding(problem[0], "error", path, node.lineno, problem[1]), node.end_lineno or node.lineno


def _file_name_findings(changes: ChangeSet) -> Iterator[Finding]:
    by_folded: dict[str, set[str]] = defaultdict(set)
    for path in changes.tracked:
        parts = PurePosixPath(path).parts
        for depth in range(1, len(parts) + 1):
            prefix = "/".join(parts[:depth])
            by_folded[prefix.casefold()].add(prefix)
    for path in changes.files:
        if not changes.is_new(path):
            continue
        parts = PurePosixPath(path).parts
        if any(_WINDOWS_INVALID.search(part) or _WINDOWS_RESERVED.match(part) for part in parts):
            yield Finding("non-portable-file-name", "error", path, 1, "path cannot be created on Windows")
        clash = next((
            other for depth in range(1, len(parts) + 1)
            for other in sorted(by_folded["/".join(parts[:depth]).casefold()] - {"/".join(parts[:depth])})
        ), None)
        if clash:
            yield Finding("case-collision", "error", path, 1,
                          f"differs from '{clash}' only by case; they collide on macOS and Windows")
        if is_sensitive_env_path(path):
            yield Finding("secret-file", "error", path, 1, "environment file with secrets must not be committed")


def load_disabled_rules(config_data: Mapping[str, Any]) -> dict[str, str]:
    """Project adaptation: {"standards": {"disabled_rules": {"<rule>": "<reason>"}}}."""
    section = config_data.get("standards", {})
    disabled = section.get("disabled_rules", {}) if isinstance(section, dict) else None
    if not isinstance(disabled, dict):
        raise StandardsCheckError("config standards.disabled_rules must be an object: rule -> reason")
    for rule, reason in disabled.items():
        if rule not in RULE_ITEMS:
            raise StandardsCheckError(f"config standards.disabled_rules: unknown rule '{rule}'")
        if not isinstance(reason, str) or not reason.strip():
            raise StandardsCheckError(f"config standards.disabled_rules: '{rule}' needs a reason")
    return disabled


def run_standards_check(changes: ChangeSet, disabled_rules: Mapping[str, str] | None = None) -> dict[str, Any]:
    disabled = dict(disabled_rules or {})
    findings = list(_file_name_findings(changes))
    for path in changes.files:
        if not path.endswith(".py"):
            continue
        source = changes.read(path)
        changed = changes.changed_lines(path)
        lines = source.splitlines()
        for finding, end_line in _python_findings(source, path):
            span = range(finding.line, end_line + 1)
            if changed is not None and changed.isdisjoint(span):
                continue
            allowed = {m for n in span for m in _SUPPRESS.findall(lines[n - 1] if n <= len(lines) else "")}
            if finding.rule not in allowed:
                findings.append(finding)
    untested = source_without_tests(changes.files)
    if untested:
        findings.append(Finding(untested.rule, untested.severity, untested.file, untested.line, untested.message))

    findings = sorted(
        (f for f in findings if f.rule not in disabled), key=lambda f: (f.file, f.line, f.rule, f.message)
    )
    errors = sum(f.severity == "error" for f in findings)
    return {
        "ok": errors == 0,
        "files_checked": len(changes.files),
        "error_count": errors,
        "warning_count": len(findings) - errors,
        "disabled_rules": disabled,
        "findings": [f.to_dict() for f in findings],
    }

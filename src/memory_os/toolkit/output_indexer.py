"""Zero-dependency SQLite FTS5 tool-output indexer (context-mode offloading)."""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import subprocess
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

DEFAULT_THRESHOLD_BYTES = 4096
MAX_OUTPUT_BYTES = 10 * 1024 * 1024
DEFAULT_TIMEOUT_SEC = 120.0
DEFAULT_MAX_RUNS = 50
DEFAULT_CHUNK_LINES = 40
DEFAULT_CHUNK_BYTES = 2048
MAX_HIGHLIGHTS = 8
MAX_HIGHLIGHT_CHARS = 240
MAX_FTS_TOKENS = 32

_HIGHLIGHT_RE = re.compile(
    r"\b(error|fail|failed|failure|warning|traceback|exception|critical|fatal|assertionerror)\b",
    re.IGNORECASE,
)
_FTS_TOKEN_RE = re.compile(r"[A-Za-z0-9_]+")


def sanitize_fts_query(query: str, join_op: str = " ") -> str:
    """Convert arbitrary text into a safe FTS5 match expression."""
    tokens = _FTS_TOKEN_RE.findall(query or "")[:MAX_FTS_TOKENS]
    if not tokens:
        return ""
    quoted = [f'"{tok}"' for tok in tokens]
    if join_op.strip().upper() == "OR":
        return " OR ".join(quoted)
    return " ".join(quoted)


def extract_highlights(lines: List[str], limit: int = MAX_HIGHLIGHTS) -> List[str]:
    """Extract up to `limit` error/FAIL/WARNING/Traceback lines."""
    hits: List[str] = []
    seen = set()
    for idx, raw in enumerate(lines, start=1):
        stripped = raw.strip()
        if not stripped or not _HIGHLIGHT_RE.search(stripped):
            continue
        clipped = stripped[:MAX_HIGHLIGHT_CHARS]
        if clipped in seen:
            continue
        seen.add(clipped)
        hits.append(f"L{idx}: {clipped}")
        if len(hits) >= limit:
            break
    return hits


def chunk_lines_text(
    lines: List[str],
    max_lines: int = DEFAULT_CHUNK_LINES,
    max_bytes: int = DEFAULT_CHUNK_BYTES,
) -> List[Tuple[int, int, str]]:
    """Split lines into (start_line, end_line, text) blocks."""
    if not lines:
        return [(1, 1, "")]
    chunks: List[Tuple[int, int, str]] = []
    buf: List[str] = []
    buf_bytes = 0
    start_line = 1

    for idx, line in enumerate(lines, start=1):
        line_bytes = len(line.encode("utf-8")) + 1
        if buf and (len(buf) >= max_lines or buf_bytes + line_bytes > max_bytes):
            chunks.append((start_line, idx - 1, "\n".join(buf)))
            buf = []
            buf_bytes = 0
            start_line = idx
        buf.append(line)
        buf_bytes += line_bytes

    if buf:
        chunks.append((start_line, len(lines), "\n".join(buf)))
    return chunks


class ToolOutputIndexer:
    """Indexes large CLI outputs into project-local SQLite FTS5 with WAL + pruning."""

    def __init__(
        self,
        root_dir: Optional[Path | str] = None,
        db_path: Optional[Path | str] = None,
        max_runs: int = DEFAULT_MAX_RUNS,
        chunk_lines: int = DEFAULT_CHUNK_LINES,
        chunk_bytes: int = DEFAULT_CHUNK_BYTES,
    ) -> None:
        base = Path(root_dir) if root_dir is not None else Path.cwd()
        self.db_path = Path(db_path) if db_path is not None else base / "memory" / "tool_outputs.db"
        self.max_runs = max(1, int(max_runs))
        self.chunk_lines = max(1, int(chunk_lines))
        self.chunk_bytes = max(128, int(chunk_bytes))
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")
        return conn

    def _init_db(self) -> None:
        conn = self._connect()
        try:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS tool_runs (
                    run_id TEXT PRIMARY KEY,
                    command TEXT NOT NULL,
                    exit_code INTEGER NOT NULL,
                    byte_count INTEGER NOT NULL,
                    line_count INTEGER NOT NULL,
                    chunk_count INTEGER NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE VIRTUAL TABLE IF NOT EXISTS tool_chunks_fts USING fts5(
                    run_id UNINDEXED,
                    start_line UNINDEXED,
                    end_line UNINDEXED,
                    content
                )
                """
            )
            conn.commit()
        finally:
            conn.close()

    def _prune_old_runs(self, conn: sqlite3.Connection) -> int:
        rows = conn.execute(
            """
            SELECT run_id FROM tool_runs
            ORDER BY created_at DESC, rowid DESC
            LIMIT -1 OFFSET ?
            """,
            (self.max_runs,),
        ).fetchall()
        stale_ids = [row["run_id"] for row in rows]
        if not stale_ids:
            return 0
        placeholders = ",".join("?" for _ in stale_ids)
        conn.execute(
            f"DELETE FROM tool_chunks_fts WHERE run_id IN ({placeholders})",
            stale_ids,
        )
        conn.execute(
            f"DELETE FROM tool_runs WHERE run_id IN ({placeholders})",
            stale_ids,
        )
        return len(stale_ids)

    def index_output(
        self,
        command: str,
        output: str,
        exit_code: int,
        threshold_bytes: int = DEFAULT_THRESHOLD_BYTES,
        max_output_bytes: int = MAX_OUTPUT_BYTES,
        timed_out: bool = False,
    ) -> Dict[str, Any]:
        """Return passthrough if <= threshold_bytes; else index into FTS5 and return summary."""
        safe_threshold = max(0, int(threshold_bytes))
        safe_cap = max(1, int(max_output_bytes))
        encoded = output.encode("utf-8", errors="replace")
        truncated = len(encoded) > safe_cap
        if truncated:
            encoded = encoded[:safe_cap]
            output = encoded.decode("utf-8", errors="ignore")
        raw_bytes = len(encoded)

        if raw_bytes <= safe_threshold:
            return {
                "indexed": False,
                "exit_code": int(exit_code),
                "bytes": raw_bytes,
                "truncated": truncated,
                "timed_out": bool(timed_out),
                "output": output,
            }

        lines = output.splitlines()
        chunks = chunk_lines_text(lines, max_lines=self.chunk_lines, max_bytes=self.chunk_bytes)
        run_id = f"run_{uuid.uuid4().hex[:12]}"
        created_at = datetime.now(timezone.utc).isoformat()

        conn = self._connect()
        try:
            conn.execute(
                """
                INSERT INTO tool_runs (run_id, command, exit_code, byte_count, line_count, chunk_count, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (run_id, command, int(exit_code), raw_bytes, len(lines), len(chunks), created_at),
            )
            conn.executemany(
                """
                INSERT INTO tool_chunks_fts (run_id, start_line, end_line, content)
                VALUES (?, ?, ?, ?)
                """,
                [(run_id, start, end, text) for start, end, text in chunks],
            )
            self._prune_old_runs(conn)
            conn.commit()
        finally:
            conn.close()

        return {
            "indexed": True,
            "run_id": run_id,
            "exit_code": int(exit_code),
            "bytes": raw_bytes,
            "lines": len(lines),
            "chunks": len(chunks),
            "truncated": truncated,
            "timed_out": bool(timed_out),
            "highlights": extract_highlights(lines),
            "head": lines[:5],
            "tail": lines[-5:] if lines else [],
            "search_hint": f'memory_os exec-search {run_id} "<query>"',
        }

    def _run_fts_query(
        self,
        conn: sqlite3.Connection,
        run_id: str,
        match_expr: str,
        limit: int,
    ) -> List[Dict[str, Any]]:
        try:
            rows = conn.execute(
                """
                SELECT
                    start_line,
                    end_line,
                    snippet(tool_chunks_fts, 3, '[', ']', '...', 24) AS snippet,
                    bm25(tool_chunks_fts) AS rank_score
                FROM tool_chunks_fts
                WHERE run_id = ? AND tool_chunks_fts MATCH ?
                ORDER BY rank_score ASC
                LIMIT ?
                """,
                (run_id, match_expr, limit),
            ).fetchall()
        except sqlite3.OperationalError as exc:
            print(f"Warning: FTS5 query rejected: {exc}", file=sys.stderr)
            return []
        return [
            {
                "start_line": int(row["start_line"]),
                "end_line": int(row["end_line"]),
                "snippet": str(row["snippet"] or ""),
                "score": round(abs(float(row["rank_score"])), 4),
            }
            for row in rows
        ]

    def search_output(self, run_id: str, query: str, limit: int = 5) -> Dict[str, Any]:
        """BM25 FTS5 search restricted to `run_id` with safe query sanitization."""
        safe_limit = max(1, int(limit))
        and_expr = sanitize_fts_query(query, join_op=" ")
        conn = self._connect()
        try:
            exists = conn.execute(
                "SELECT 1 FROM tool_runs WHERE run_id = ?",
                (run_id,),
            ).fetchone()
            run_found = exists is not None
            if not run_found or not and_expr:
                return {
                    "run_id": run_id,
                    "query": query,
                    "sanitized_query": and_expr,
                    "run_found": run_found,
                    "count": 0,
                    "matches": [],
                }

            matches = self._run_fts_query(conn, run_id, and_expr, safe_limit)
            used_expr = and_expr
            if not matches:
                or_expr = sanitize_fts_query(query, join_op="OR")
                if or_expr and or_expr != and_expr:
                    matches = self._run_fts_query(conn, run_id, or_expr, safe_limit)
                    used_expr = or_expr
        finally:
            conn.close()

        return {
            "run_id": run_id,
            "query": query,
            "sanitized_query": used_expr,
            "run_found": True,
            "count": len(matches),
            "matches": matches,
        }


def _format_indexed_text(result: Dict[str, Any]) -> str:
    """Format compact telegraphic summary for terminal output."""
    if not result.get("indexed"):
        return str(result.get("output", ""))
    lines = [
        f"run_id={result['run_id']} exit={result['exit_code']} "
        f"bytes={result['bytes']} lines={result['lines']} chunks={result['chunks']}"
    ]
    highlights = result.get("highlights") or []
    if highlights:
        lines.append("highlights:")
        lines.extend(f"  {item}" for item in highlights)
    head = result.get("head") or []
    if head:
        lines.append("head:")
        lines.extend(f"  {item}" for item in head)
    tail = result.get("tail") or []
    if tail:
        lines.append("tail:")
        lines.extend(f"  {item}" for item in tail)
    lines.append(f"hint: {result['search_hint']}")
    return "\n".join(lines)


def _decode_stream(data: Any) -> str:
    """Safely decode str/bytes/None stream fragments."""
    if data is None:
        return ""
    if isinstance(data, bytes):
        return data.decode("utf-8", errors="replace")
    return str(data)


def _combine_streams(stdout: Any, stderr: Any) -> str:
    out = _decode_stream(stdout)
    err = _decode_stream(stderr)
    return f"{out}\n{err}" if (out and err) else (out or err)


def handle_exec_indexed_cli(args: argparse.Namespace, config: Any) -> int:
    """CLI handler for `memory_os exec-indexed`."""
    raw_cmd = list(getattr(args, "cmd", None) or [])
    if raw_cmd and raw_cmd[0] == "--":
        raw_cmd = raw_cmd[1:]
    timed_out = False

    if getattr(args, "stdin", False):
        output = sys.stdin.read(MAX_OUTPUT_BYTES + 1)
        exit_code = 0
        cmd_label = " ".join(raw_cmd) if raw_cmd else "<stdin>"
    else:
        if not raw_cmd:
            print("Error: provide -- <command...> or --stdin", file=sys.stderr)
            return 2
        cmd_label = " ".join(raw_cmd)
        timeout_val = float(getattr(args, "timeout", DEFAULT_TIMEOUT_SEC))
        try:
            proc = subprocess.run(
                raw_cmd,
                shell=False,
                capture_output=True,
                text=True,
                errors="replace",
                timeout=timeout_val if timeout_val > 0 else None,
            )
            output = _combine_streams(proc.stdout, proc.stderr)
            exit_code = int(proc.returncode)
        except subprocess.TimeoutExpired as exc:
            timed_out = True
            output = _combine_streams(exc.stdout, exc.stderr)
            exit_code = 124
        except OSError as exc:
            print(f"Error: failed to execute command: {exc}", file=sys.stderr)
            return 127

    indexer = ToolOutputIndexer(root_dir=config.root_dir)
    result = indexer.index_output(
        command=cmd_label,
        output=output,
        exit_code=exit_code,
        threshold_bytes=int(getattr(args, "threshold", DEFAULT_THRESHOLD_BYTES)),
        timed_out=timed_out,
    )

    if getattr(args, "json", False):
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        rendered = _format_indexed_text(result)
        if rendered:
            end = "" if (not result.get("indexed") and rendered.endswith("\n")) else "\n"
            print(rendered, end=end)
    return exit_code


def handle_exec_search_cli(args: argparse.Namespace, config: Any) -> int:
    """CLI handler for `memory_os exec-search`."""
    indexer = ToolOutputIndexer(root_dir=config.root_dir)
    result = indexer.search_output(
        run_id=args.run_id,
        query=args.query,
        limit=int(getattr(args, "limit", 5)),
    )
    if getattr(args, "json", False):
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0 if result["run_found"] else 1

    if not result["run_found"]:
        print(f"Error: run_id '{args.run_id}' not found", file=sys.stderr)
        return 1
    if not result["matches"]:
        print(f"No matches for run_id={args.run_id} query={args.query!r}")
        return 0
    for match in result["matches"]:
        print(f"[L{match['start_line']}-L{match['end_line']}] score={match['score']}: {match['snippet']}")
    return 0

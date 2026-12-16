"""Unit tests for ToolOutputIndexer and exec-indexed / exec-search CLI."""

from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
from pathlib import Path

from memory_os.toolkit.output_indexer import ToolOutputIndexer, sanitize_fts_query


def _make_large_log(line_count: int = 160) -> str:
    lines = [f"INFO step {i:03d}: processing record alpha_{i}" for i in range(1, line_count + 1)]
    lines[10] = "WARNING: deprecated api endpoint detected"
    lines[45] = "ERROR: database connection timeout on shard_7"
    lines[70] = "Traceback (most recent call last):"
    lines[95] = "FAILED tests/test_billing.py::test_charge - AssertionError: expected 200"
    lines[120] = "CRITICAL: worker pool exhausted"
    return "\n".join(lines) + "\n"


def test_passthrough_below_or_equal_threshold(tmp_path: Path) -> None:
    indexer = ToolOutputIndexer(root_dir=tmp_path)
    text = "hello world\n"
    res = indexer.index_output(command="echo hello", output=text, exit_code=0, threshold_bytes=4096)
    assert res["indexed"] is False
    assert res["exit_code"] == 0
    assert res["bytes"] == len(text.encode("utf-8"))
    assert res["output"] == text

    exact = "x" * 128
    res_exact = indexer.index_output(command="exact", output=exact, exit_code=0, threshold_bytes=128)
    assert res_exact["indexed"] is False
    assert res_exact["bytes"] == 128


def test_index_large_output_wal_highlights_and_bm25_search(tmp_path: Path) -> None:
    indexer = ToolOutputIndexer(root_dir=tmp_path)
    big_log = _make_large_log(160)
    res = indexer.index_output(command="pytest", output=big_log, exit_code=1, threshold_bytes=512)

    assert res["indexed"] is True
    assert res["run_id"].startswith("run_")
    assert res["exit_code"] == 1
    assert res["bytes"] == len(big_log.encode("utf-8"))
    assert res["lines"] == 160
    assert res["chunks"] >= 4
    assert len(res["head"]) == 5
    assert len(res["tail"]) == 5
    assert len(res["highlights"]) >= 4
    assert len(res["highlights"]) <= 8
    assert res["run_id"] in res["search_hint"]

    # Verify WAL journal mode is enabled
    conn = sqlite3.connect(str(indexer.db_path))
    try:
        mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
    finally:
        conn.close()
    assert str(mode).lower() == "wal"

    # BM25 search restricted to run_id
    found = indexer.search_output(res["run_id"], "shard_7 timeout", limit=5)
    assert found["run_found"] is True
    assert found["count"] >= 1
    hit = found["matches"][0]
    assert hit["start_line"] <= 46 <= hit["end_line"]
    assert "shard_7" in hit["snippet"]
    assert isinstance(hit["score"], float)


def test_fts5_special_char_sanitization_never_crashes(tmp_path: Path) -> None:
    indexer = ToolOutputIndexer(root_dir=tmp_path)
    big_log = _make_large_log(130)
    res = indexer.index_output(command="pytest", output=big_log, exit_code=1, threshold_bytes=512)
    run_id = res["run_id"]

    tricky_queries = [
        '***"((OR NOT)) : / \\ [] {}',
        'tests/test_billing.py::test_charge()',
        "!!!@@@###$$$%%%",
        '"" ""',
        "NOT AND NEAR/3 (error)",
    ]
    for q in tricky_queries:
        out = indexer.search_output(run_id, q, limit=5)
        assert out["run_id"] == run_id
        assert isinstance(out["matches"], list)

    assert sanitize_fts_query("!!!@@@") == ""
    hit_path = indexer.search_output(run_id, "tests/test_billing.py::test_charge()", limit=5)
    assert hit_path["count"] >= 1


def test_auto_pruning_keeps_latest_max_runs(tmp_path: Path) -> None:
    indexer = ToolOutputIndexer(root_dir=tmp_path, max_runs=3)
    run_ids = []
    for i in range(6):
        payload = f"marker_run_{i}\n" + ("line payload data\n" * 60)
        res = indexer.index_output(command=f"cmd_{i}", output=payload, exit_code=0, threshold_bytes=128)
        run_ids.append(res["run_id"])

    # Oldest 3 pruned, latest 3 retained
    for old_id in run_ids[:3]:
        res = indexer.search_output(old_id, "payload")
        assert res["run_found"] is False
        assert res["count"] == 0

    for idx, kept_id in enumerate(run_ids[3:], start=3):
        res = indexer.search_output(kept_id, f"marker_run_{idx}")
        assert res["run_found"] is True
        assert res["count"] >= 1


def test_cli_exec_indexed_stdin_and_exec_search_json(tmp_path: Path) -> None:
    big_log = _make_large_log(130)
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "memory_os",
            "--root",
            str(tmp_path),
            "exec-indexed",
            "--threshold",
            "512",
            "--stdin",
            "--json",
        ],
        input=big_log,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    indexed = json.loads(proc.stdout)
    assert indexed["indexed"] is True
    run_id = indexed["run_id"]

    search_proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "memory_os",
            "--root",
            str(tmp_path),
            "exec-search",
            run_id,
            "AssertionError billing",
            "--limit",
            "3",
            "--json",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert search_proc.returncode == 0, search_proc.stderr
    search_data = json.loads(search_proc.stdout)
    assert search_data["run_found"] is True
    assert search_data["count"] >= 1
    assert "AssertionError" in search_data["matches"][0]["snippet"]


def test_cli_exec_indexed_command_and_exit_code_passthrough(tmp_path: Path) -> None:
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "memory_os",
            "--root",
            str(tmp_path),
            "exec-indexed",
            "--threshold",
            "64",
            "--json",
            "--",
            sys.executable,
            "-c",
            "import sys; print('ERROR: boom\\n' * 10); sys.exit(3)",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 3
    payload = json.loads(proc.stdout)
    assert payload["indexed"] is True
    assert payload["exit_code"] == 3
    assert payload["timed_out"] is False
    assert payload["truncated"] is False
    assert payload["highlights"]


def test_cli_exec_indexed_timeout_returns_124_and_timed_out_true(tmp_path: Path) -> None:
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "memory_os",
            "--root",
            str(tmp_path),
            "exec-indexed",
            "--timeout",
            "0.2",
            "--threshold",
            "4096",
            "--json",
            "--",
            sys.executable,
            "-c",
            "import sys, time; print('partial_before_timeout', flush=True); time.sleep(5)",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 124
    payload = json.loads(proc.stdout)
    assert payload["exit_code"] == 124
    assert payload["timed_out"] is True
    assert "partial_before_timeout" in payload.get("output", "")


def test_output_truncation_and_fts_token_cap_and_threshold_clamp(tmp_path: Path) -> None:
    indexer = ToolOutputIndexer(root_dir=tmp_path)
    huge_text = ("line_payload_value_12345\n") * 200
    res = indexer.index_output(
        command="big_cmd",
        output=huge_text,
        exit_code=0,
        threshold_bytes=-10,
        max_output_bytes=512,
    )
    assert res["indexed"] is True
    assert res["truncated"] is True
    assert res["bytes"] <= 512

    # >32 tokens are capped to 32 in sanitize_fts_query
    many_tokens = " ".join(f"tok{i}" for i in range(60))
    sanitized = sanitize_fts_query(many_tokens)
    assert len(sanitized.split()) == 32


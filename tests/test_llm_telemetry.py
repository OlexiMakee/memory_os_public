import json
import sqlite3
from argparse import Namespace
from pathlib import Path

import pytest

from memory_os.cli_groups.memory_cmds import cmd_stats
from memory_os.core import llm_service
from memory_os.core.config import MemoryOSConfig
from memory_os.core.core import MemoryOS
from memory_os.core.llm_service import LlmReply
from memory_os.core.run_context import RUN_ID_ENV, current_run_id
from memory_os.core.telemetry import create_llm_service
from memory_os.modules.optimizer import RouteOptimizer
from memory_os.toolkit.daemon_schedule import ScheduleEngine

SECRET = "customer secret 4111"


@pytest.fixture
def config(tmp_path: Path, monkeypatch) -> MemoryOSConfig:
    monkeypatch.setenv(RUN_ID_ENV, "run-test")
    monkeypatch.setenv("OLLAMA_MODEL", "qwen3:4b")
    monkeypatch.setenv("GROQ_API_KEY", "key")
    monkeypatch.setattr(llm_service, "_call_ollama", lambda *a, **k: LlmReply(f"answer {SECRET}", 120, 30))
    return MemoryOSConfig(str(tmp_path / "memory_os.config.json"))


def _rows(config: MemoryOSConfig) -> list[dict]:
    conn = MemoryOS(config).get_connection()
    try:
        return [dict(row) for row in conn.execute("SELECT * FROM memory_os_telemetry ORDER BY id")]
    finally:
        conn.close()


def test_a_call_is_recorded_under_the_run_without_its_text(config):
    answer = create_llm_service(config).call_llm(SECRET, "system", provider="ollama", prompt_name="compact")

    [row] = _rows(config)
    assert answer == f"answer {SECRET}"
    assert (row["run_id"], row["prompt_name"], row["provider_id"], row["model_id"]) == (
        "run-test", "compact", "ollama", "qwen3:4b")
    assert (row["input_tokens"], row["output_tokens"], row["cost"], row["status"]) == (120, 30, 0.0, "success")
    assert SECRET not in json.dumps(row)


def test_a_failed_provider_is_recorded_and_the_error_still_raised(config, monkeypatch):
    def refuse(*_args, **_kwargs):
        raise OSError("connection refused")

    monkeypatch.setattr(llm_service, "_call_ollama", refuse)
    with pytest.raises(RuntimeError):
        create_llm_service(config).call_llm("hi", "system", provider="ollama")

    assert [row["status"] for row in _rows(config)] == ["error"]


def test_cloud_cost_is_unknown_rather_than_free(config, monkeypatch, capsys):
    monkeypatch.setattr(llm_service, "_post_json", lambda *a, **k: {
        "choices": [{"message": {"content": "ok"}}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 2, "prompt_tokens_details": {"cached_tokens": 4}},
    })
    create_llm_service(config).call_llm("hi", "system", provider="groq", model="m", prompt_name="p")
    monkeypatch.setenv(RUN_ID_ENV, "run-other")
    create_llm_service(config).call_llm("hi", "system", provider="ollama", prompt_name="p")

    assert [(r["cost"], r["cached_tokens"]) for r in _rows(config)] == [(None, 4), (0.0, 0)]
    assert cmd_stats(Namespace(json=True, run_id="run-test"), config) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["Total"]["calls"] == report["Total"]["calls_without_known_cost"] == 1
    assert [run["run_id"] for run in report["Recent_Runs"]] == ["run-test"]
    assert RouteOptimizer(MemoryOS(config)).recommend_route("p")["provider_id"] == "ollama"


def test_disabled_telemetry_writes_nothing(config):
    config.data["telemetry"] = {"enabled": False}
    create_llm_service(config).call_llm("hi", "system", provider="ollama")
    assert _rows(config) == []


def test_version_1_database_is_migrated(config):
    config.db_path.parent.mkdir(parents=True, exist_ok=True)
    MemoryOS(config)
    conn = sqlite3.connect(config.db_path)
    conn.execute("DROP INDEX idx_telemetry_run")
    for table in ("memory_os_telemetry", "memory_os_performance"):
        conn.execute(f"ALTER TABLE {table} DROP COLUMN run_id")
    conn.execute(
        "INSERT INTO memory_os_telemetry (prompt_name, prompt_version, prompt_hash, provider_id, model_id, status) "
        "VALUES ('old', '', '', 'ollama', 'm', 'success')"
    )
    conn.execute("PRAGMA user_version = 1")
    conn.commit()
    conn.close()

    create_llm_service(config).call_llm("hi", "system", provider="ollama", prompt_name="new")

    assert [(row["prompt_name"], row["run_id"]) for row in _rows(config)] == [("old", ""), ("new", "run-test")]


def test_run_id_is_stable_in_a_process_and_checked(monkeypatch):
    monkeypatch.setenv(RUN_ID_ENV, "")
    assert current_run_id() == current_run_id()
    monkeypatch.setenv(RUN_ID_ENV, "../escape")
    with pytest.raises(ValueError):
        current_run_id()


def test_each_daemon_job_gets_its_own_run(monkeypatch):
    monkeypatch.setenv(RUN_ID_ENV, "run-daemon")
    seen = []
    engine = ScheduleEngine()
    for name in ("first", "second"):
        engine.add_task(name, 0, lambda: seen.append(current_run_id()))

    class Log:
        def info(self, *_a, **_k): ...
        error = info

    engine.run_pending(Log())

    assert len({*seen, "run-daemon"}) == 3

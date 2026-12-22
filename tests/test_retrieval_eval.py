import json
from pathlib import Path

from memory_os.core.config import MemoryOSConfig
from memory_os.core.repository import MemoryRepository
from memory_os.core.storage import FileSystemMemoryStorage
from memory_os.modules.search import MemorySearcher
from memory_os.toolkit.eval_runner import EvalRunner


def _cfg(root: Path) -> MemoryOSConfig:
    return MemoryOSConfig(config_path=str(root / "memory_os.config.json"))


def _write_nodes(path: Path, nodes: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "".join(json.dumps(node, ensure_ascii=False) + "\n" for node in nodes),
        encoding="utf-8",
    )


def _node(node_id: str, summary: str, tags: list[str] | None = None) -> dict:
    return {
        "id": node_id,
        "type": "fact",
        "summary": summary,
        "evidence": ["tests/test_retrieval_eval.py"],
        "status": "verified",
        "freshness": "2026-07-01T00:00:00Z",
        "trust": "verified",
        "related_nodes": [],
        "tags": tags or [],
    }


def test_curated_memory_recall_at_5(tmp_path):
    config_path = tmp_path / "memory_os.config.json"
    config_path.write_text(json.dumps({"version": "0.1"}), encoding="utf-8")
    config = _cfg(tmp_path)

    nodes = [
        _node(
            "arch:memory-os-core-layout",
            "Memory OS source layout: core repository graph CRUD, modules search lifecycle validator, toolkit agent_comm workspace link_inferrer graph_mapper, adapters telegram_polling, cli subcommands.",
            ["architecture", "layout"],
        ),
        _node(
            "arch:swarm-protocol",
            "Swarm protocol: agent_comm send writes inbox jsonl, sends tmux send-keys to pane, TASK_ASSIGN can use inbox-only fallback, STATUS_REPORT writes done signal.",
            ["swarm", "transport"],
        ),
        _node(
            "arch:memory-graph-schema",
            "Memory graph schema: nodes jsonl has id type summary status trust tags freshness evidence; edges jsonl stores source target type relation; SQLite FTS sync indexes graph_nodes.",
            ["memory", "schema"],
        ),
        _node(
            "arch:agent-registry",
            "Agent registry: agent_context agents registry toml maps agent_id to tmux_target and records capabilities context_window cost_class risk_max system_prompt_file.",
            ["swarm", "registry"],
        ),
        _node(
            "arch:task-lifecycle",
            "Task lifecycle: created running done blocked; task_events jsonl records feed, inbox AGENT jsonl stores payloads, done TASK_ID json is written by STATUS_REPORT.",
            ["task", "lifecycle"],
        ),
        _node(
            "strategy:open-items-20260701",
            "Open items: datetime utcnow cleanup, retrieval eval recall at five, curated knowledge nodes, agy tmux wake audit, sparse graph improvement.",
            ["strategy", "open_items"],
        ),
        _node(
            "strategy:collab-agy-codex",
            "Collaboration protocol agy codex: codex handles implementation tests datetime fixes eval suites; agy handles architecture review knowledge curation swarm coordination tmux audit.",
            ["strategy", "collaboration"],
        ),
    ]
    _write_nodes(config.memory_dir / "nodes.jsonl", nodes)
    _write_nodes(config.memory_dir / "edges.jsonl", [])

    MemoryRepository(FileSystemMemoryStorage(), config).sync_sqlite()
    searcher = MemorySearcher(config)

    cases = [
        ("which code area owns graph CRUD search lifecycle validator", "arch:memory-os-core-layout"),
        ("how does swarm send write inbox and tmux send keys", "arch:swarm-protocol"),
        ("what fields define nodes jsonl status trust evidence tags", "arch:memory-graph-schema"),
        ("where is tmux_target mapped for each agent_id", "arch:agent-registry"),
        ("where does STATUS_REPORT write done TASK_ID json", "arch:task-lifecycle"),
        ("what open item tracks retrieval eval recall at five", "strategy:open-items-20260701"),
        ("who handles implementation tests and who handles knowledge curation", "strategy:collab-agy-codex"),
    ]

    misses = []
    for question, expected_id in cases:
        top_ids = [row["id"] for row in searcher.search_memory(question, depth=0)[:5]]
        if expected_id not in top_ids:
            misses.append({"question": question, "expected": expected_id, "top5": top_ids})

    recall_at_5 = (len(cases) - len(misses)) / len(cases)
    assert recall_at_5 == 1.0, misses


def test_search_ranks_high_confidence_above_low(tmp_path):
    """Phase 3: equal lexical match — verified full-confidence node must outrank a low-confidence draft."""
    import json
    from memory_os.core.config import MemoryOSConfig

    (tmp_path / "memory").mkdir()
    (tmp_path / "agent_context").mkdir()
    (tmp_path / "memory_os.config.json").write_text(json.dumps({"version": "0.1"}), encoding="utf-8")
    nodes = [
        {"id": "fact:lowconf-widget", "type": "fact", "summary": "widget frobnicator details", "status": "draft", "confidence": 0.2, "evidence": []},
        {"id": "fact:highconf-widget", "type": "fact", "summary": "widget frobnicator details", "status": "verified", "confidence": 1.0, "evidence": []},
    ]
    (tmp_path / "memory" / "nodes.jsonl").write_text(
        "\n".join(json.dumps(n) for n in nodes) + "\n", encoding="utf-8"
    )
    (tmp_path / "memory" / "edges.jsonl").write_text("", encoding="utf-8")

    import os
    cwd = os.getcwd()
    os.chdir(tmp_path)
    try:
        config = MemoryOSConfig(str(tmp_path / "memory_os.config.json"))
        from memory_os.modules.search import MemorySearcher
        searcher = MemorySearcher(config)
        results = searcher.search_memory("widget frobnicator", depth=0)
    finally:
        os.chdir(cwd)

    ids = [r["id"] for r in results]
    assert ids.index("fact:highconf-widget") < ids.index("fact:lowconf-widget")


def _suite(tmp_path: Path, monkeypatch, cases: list[dict], results: list[dict]) -> EvalRunner:
    """A suite whose searcher returns fixed results, so only the scoring is under test."""
    suite_dir = tmp_path / "evals" / "retrieval-relevance"
    suite_dir.mkdir(parents=True)
    (suite_dir / "config.json").write_text(json.dumps({"kind": "local", "pass_threshold": 1.0}), encoding="utf-8")
    _write_nodes(suite_dir / "nodes.jsonl", [])
    _write_nodes(suite_dir / "cases.jsonl", cases)

    class FakeSearcher:
        def __init__(self, *args, **kwargs):
            pass

        def search_memory(self, query, depth=1):
            assert depth == 0
            return results

    monkeypatch.setattr("memory_os.toolkit.eval_runner.EVALS_DIR", tmp_path / "evals")
    monkeypatch.setattr("memory_os.toolkit.eval_runner.MemorySearcher", FakeSearcher)
    return EvalRunner(_cfg(tmp_path))


def test_eval_counts_only_the_top_five(tmp_path, monkeypatch):
    results = [{"id": f"node-{idx}"} for idx in range(5)] + [{"id": "target"}]
    runner = _suite(tmp_path, monkeypatch, [{"id": "c", "query": "q", "expected_ids": ["target"]}], results)

    result = runner.run("retrieval-relevance")

    assert (result["recall_at_5"], result["precision_at_5"], result["mrr"]) == (0.0, 0.0, 0.0)
    assert result["ok"] is False


def test_eval_scores_rank_recall_and_precision(tmp_path, monkeypatch):
    results = [{"id": "x"}, {"id": "a"}, {"id": "y"}, {"id": "b"}]
    runner = _suite(tmp_path, monkeypatch, [{"id": "c", "query": "q", "expected_ids": ["a", "b"]}], results)

    result = runner.run("retrieval-relevance")

    assert (result["recall_at_5"], result["precision_at_5"], result["mrr"]) == (1.0, 0.5, 0.5)


def test_eval_precision_divides_by_returned_results(tmp_path, monkeypatch):
    runner = _suite(tmp_path, monkeypatch, [{"id": "c", "query": "q", "expected_ids": ["a"]}], [{"id": "a"}])

    assert runner.run("retrieval-relevance")["precision_at_5"] == 1.0


def test_eval_fails_a_case_when_an_unwanted_node_is_returned(tmp_path, monkeypatch):
    cases = [
        {"id": "clean", "category": "outdated", "query": "q", "absent_ids": ["other"]},
        {"id": "leaked", "category": "outdated", "query": "q", "absent_ids": ["old"]},
    ]
    runner = _suite(tmp_path, monkeypatch, cases, [{"id": "old"}])

    result = runner.run("retrieval-relevance")

    assert [case["passed"] for case in result["cases"]] == [True, False]
    assert result["categories"] == {"outdated": 0.5}


def test_shipped_suite_ignores_the_project_graph(tmp_path):
    """The result describes the search code, so an empty project gets the same score as any other."""
    result = EvalRunner(_cfg(tmp_path)).run("retrieval-relevance")

    assert result["ok"] is True, result.get("error")
    assert len(result["cases"]) >= 70
    weak = {name for name, rate in result["categories"].items() if rate < 1.0}
    assert weak <= {"paraphrase"}, [case for case in result["cases"] if not case["passed"]]


def test_every_shipped_suite_runs(tmp_path):
    runner = EvalRunner(_cfg(tmp_path))
    assert [runner.run(suite["name"])["status"] for suite in runner.list_suites()] == ["ok"]


def test_search_matches_other_word_forms(tmp_path):
    config = _cfg(tmp_path)
    _write_nodes(config.memory_dir / "nodes.jsonl", [
        _node("fact:discount", "Знижка не може перевищувати 40 відсотків"),
        _node("fact:delivery", "Доставка коштує 80 гривень"),
    ])
    MemoryRepository(FileSystemMemoryStorage(), config).sync_sqlite()

    results = MemorySearcher(config).search_memory("максимальні знижки", depth=0)

    assert [row["id"] for row in results] == ["fact:discount"]


def test_equal_scores_keep_a_fixed_order(tmp_path):
    config = _cfg(tmp_path)
    ids = [f"fact:{letter}" for letter in "hgfedcba"]
    _write_nodes(config.memory_dir / "nodes.jsonl", [_node(node_id, "rotate vault keys") for node_id in ids])
    MemoryRepository(FileSystemMemoryStorage(), config).sync_sqlite()

    results = MemorySearcher(config).search_memory("rotate vault keys", depth=0)

    assert [row["id"] for row in results] == sorted(ids)

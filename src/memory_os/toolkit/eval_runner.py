import json
import shutil
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from memory_os.core.config import MemoryOSConfig
from memory_os.core.core import MemoryOS
from memory_os.core.repository import MemoryRepository
from memory_os.core.storage import FileSystemMemoryStorage
from memory_os.modules.embedding_provider import LocalEmbeddingProvider
from memory_os.modules.search import MemorySearcher


EVALS_DIR = Path(__file__).resolve().parent / "evals"
MAX_EVAL_FILE_BYTES = 10 * 1024 * 1024
TOP_K = 5


class _CorpusConfig(MemoryOSConfig):
    """Limits search to the suite's own graph: no global, configured or packaged memory roots."""

    @property
    def memory_roots(self) -> list[Path]:
        return [self.root_dir]

    @property
    def internal_memory_dir(self) -> Path:
        return self.root_dir / "internal"


class EvalRunner:
    """Runs deterministic local eval suites."""

    def __init__(self, config: MemoryOSConfig):
        self.config = config

    def list_suites(self) -> list[dict[str, Any]]:
        suites = []
        if not EVALS_DIR.exists():
            return suites

        for suite_dir in sorted(path for path in EVALS_DIR.iterdir() if path.is_dir()):
            if not self._is_under_evals_dir(suite_dir):
                continue
            try:
                suite_config = self._load_suite_config(suite_dir)
                case_count = len(self._load_cases(suite_dir))
            except Exception:
                continue

            suites.append({
                "name": suite_dir.name,
                "kind": suite_config.get("kind", ""),
                "pass_threshold": self._normalize_threshold(
                    suite_config.get("pass_threshold", 1.0)
                ),
                "case_count": case_count,
                "description": suite_config.get("description", ""),
            })
        return suites

    def run(self, suite_name: str) -> dict[str, Any]:
        suite_dir = EVALS_DIR / suite_name
        if not self._is_under_evals_dir(suite_dir) or not suite_dir.is_dir():
            return self._error_result(suite_name, "", 1.0, f"suite not found: {suite_name}")

        try:
            suite_config = self._load_suite_config(suite_dir)
            cases = self._load_cases(suite_dir)
        except Exception as exc:
            return self._error_result(suite_name, "", 1.0, f"failed to load suite: {exc}")

        kind = suite_config.get("kind", "")
        pass_threshold = self._normalize_threshold(suite_config.get("pass_threshold", 1.0))

        if kind == "local" and suite_name == "retrieval-relevance":
            return self._run_retrieval_relevance(suite_dir, kind, pass_threshold, cases)

        return self._error_result(suite_name, kind, pass_threshold, f"unsupported suite kind: {kind}")

    def compare(self, baseline: dict[str, Any], candidate: dict[str, Any]) -> dict[str, Any]:
        baseline_cases = {
            case.get("id"): bool(case.get("passed"))
            for case in baseline.get("cases", [])
            if case.get("id") is not None
        }
        candidate_cases = {
            case.get("id"): bool(case.get("passed"))
            for case in candidate.get("cases", [])
            if case.get("id") is not None
        }

        flipped = []
        for case_id in sorted(set(baseline_cases) | set(candidate_cases)):
            before = baseline_cases.get(case_id)
            after = candidate_cases.get(case_id)
            if before != after:
                flipped.append({
                    "id": case_id,
                    "baseline_passed": before,
                    "candidate_passed": after,
                })

        return {
            "baseline_suite": baseline.get("suite"),
            "candidate_suite": candidate.get("suite"),
            "pass_rate_delta": (
                float(candidate.get("pass_rate", 0.0)) -
                float(baseline.get("pass_rate", 0.0))
            ),
            "flipped_cases": flipped,
        }

    @contextmanager
    def _corpus_searcher(self, suite_dir: Path) -> Iterator[MemorySearcher]:
        # The suite measures the search code, so the graph is fixed. Searching the current
        # project's graph would fail in every project that lacks the expected nodes.
        with tempfile.TemporaryDirectory(prefix="memory_os_eval_") as tmp:
            root = Path(tmp)
            memory_dir = root / "memory"
            memory_dir.mkdir()
            shutil.copyfile(suite_dir / "nodes.jsonl", memory_dir / "nodes.jsonl")
            (memory_dir / "edges.jsonl").touch()
            config = _CorpusConfig(config_path=str(root / "memory_os.config.json"))
            repository = MemoryRepository(FileSystemMemoryStorage(), config, indexer=MemoryOS(config))
            repository.sync_sqlite()
            yield MemorySearcher(config, repository=repository, embedding_provider=LocalEmbeddingProvider(config))

    def _run_retrieval_relevance(
        self,
        suite_dir: Path,
        kind: str,
        pass_threshold: float,
        cases: list[dict[str, Any]],
    ) -> dict[str, Any]:
        with self._corpus_searcher(suite_dir) as searcher:
            case_results = [self._run_retrieval_case(searcher, case) for case in cases]

        positive = [case for case in case_results if case["recall_at_5"] is not None]
        by_category: dict[str, list[dict[str, Any]]] = {}
        for case in case_results:
            by_category.setdefault(case["category"], []).append(case)
        pass_rate = self._pass_rate(case_results)
        return {
            "suite": suite_dir.name,
            "kind": kind,
            "status": "ok",
            "cases": case_results,
            "metric": f"recall@{TOP_K}/precision@{TOP_K}",
            "recall_at_5": self._mean(positive, "recall_at_5"),
            "precision_at_5": self._mean(positive, "precision_at_5"),
            "mrr": self._mean(positive, "reciprocal_rank"),
            "categories": {name: self._pass_rate(rows) for name, rows in by_category.items()},
            "pass_rate": pass_rate,
            "pass_threshold": pass_threshold,
            "ok": pass_rate >= pass_threshold,
        }

    def _run_retrieval_case(self, searcher: MemorySearcher, case: dict[str, Any]) -> dict[str, Any]:
        expected = case.get("expected_ids", [])
        absent = case.get("absent_ids", [])
        query = case.get("query", "")
        if not query or not (expected or absent):
            raise ValueError(f"case {case['id']} needs a query and expected_ids or absent_ids")

        top_ids = [result.get("id") for result in searcher.search_memory(query, depth=0)[:TOP_K]]
        hits = [rank for rank, node_id in enumerate(top_ids, start=1) if node_id in expected]
        leaked = [node_id for node_id in absent if node_id in top_ids]
        details = []
        if expected:
            details.append(f"{expected} at rank {hits[0]}" if hits else f"{expected} not in top {TOP_K}: {top_ids}")
        if leaked:
            details.append(f"unwanted {leaked} in top {TOP_K}")
        return {
            "id": case["id"],
            "category": case.get("category", ""),
            "passed": bool(hits or not expected) and not leaked,
            "detail": "; ".join(details),
            # Relevant / returned, not relevant / k: one correct node and nothing else is full precision.
            "precision_at_5": (len(hits) / len(top_ids) if top_ids else 0.0) if expected else None,
            "recall_at_5": len(hits) / len(expected) if expected else None,
            "reciprocal_rank": (1 / hits[0] if hits else 0.0) if expected else None,
        }

    @staticmethod
    def _mean(cases: list[dict[str, Any]], key: str) -> float:
        return sum(case[key] for case in cases) / len(cases) if cases else 0.0

    def _load_suite_config(self, suite_dir: Path) -> dict[str, Any]:
        path = suite_dir / "config.json"
        self._check_eval_file_size(path)
        with path.open("r", encoding="utf-8") as f:
            return json.load(f)

    def _load_cases(self, suite_dir: Path) -> list[dict[str, Any]]:
        cases = []
        path = suite_dir / "cases.jsonl"
        self._check_eval_file_size(path)
        with path.open("r", encoding="utf-8") as f:
            for line_number, line in enumerate(f, start=1):
                stripped = line.strip()
                if not stripped:
                    continue
                case = json.loads(stripped)
                if "id" not in case:
                    raise ValueError(f"case on line {line_number} is missing id")
                cases.append(case)
        return cases

    def _is_under_evals_dir(self, path: Path) -> bool:
        try:
            path.resolve().relative_to(EVALS_DIR.resolve())
        except (OSError, ValueError):
            return False
        return True

    def _check_eval_file_size(self, path: Path) -> None:
        if path.stat().st_size > MAX_EVAL_FILE_BYTES:
            raise ValueError(f"{path.name} exceeds {MAX_EVAL_FILE_BYTES} byte limit")

    def _normalize_threshold(self, value: Any) -> float:
        threshold = float(value)
        if threshold < 0.0 or threshold > 1.0:
            raise ValueError(f"pass_threshold must be between 0 and 1, got {threshold}")
        return threshold

    def _pass_rate(self, cases: list[dict[str, Any]]) -> float:
        if not cases:
            return 0.0
        passed = sum(1 for case in cases if case.get("passed"))
        return passed / len(cases)

    def _error_result(
        self,
        suite_name: str,
        kind: str,
        pass_threshold: float,
        detail: str,
    ) -> dict[str, Any]:
        return {
            "suite": suite_name,
            "kind": kind,
            "status": "error",
            "cases": [],
            "pass_rate": 0.0,
            "pass_threshold": pass_threshold,
            "ok": False,
            "error": detail,
        }

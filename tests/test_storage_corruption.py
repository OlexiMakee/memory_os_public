import json
from pathlib import Path

import pytest

from memory_os import MemoryOSConfig
from memory_os.core.repository import MemoryRepository
from memory_os.core.storage import FileSystemMemoryStorage
from memory_os.modules.validator import MemoryValidator

BROKEN = '{"id":"fact:broken","type":"fact", TRUNCATED'


def _node(node_id: str, summary: str = "Substantive summary text") -> dict:
    return {
        "id": node_id, "type": "fact", "summary": summary, "evidence": [],
        "status": "draft", "freshness": "", "trust": "unverified",
    }


@pytest.fixture
def repo(tmp_path: Path) -> MemoryRepository:
    config = MemoryOSConfig(str(tmp_path / "memory_os.config.json"))
    config.memory_dir.mkdir(parents=True)
    rows = [json.dumps(_node("fact:a")), BROKEN, json.dumps(_node("fact:b"))]
    (config.memory_dir / "nodes.jsonl").write_text("\n".join(rows) + "\n", encoding="utf-8")
    (config.memory_dir / "edges.jsonl").touch()
    return MemoryRepository(FileSystemMemoryStorage(), config)


def _lines(repo: MemoryRepository) -> list[str]:
    return (repo.config.memory_dir / "nodes.jsonl").read_text(encoding="utf-8").splitlines()


def test_graph_rewrites_keep_unparsable_line(repo: MemoryRepository) -> None:
    repo.update_node("fact:a", {"status": "verified"})
    repo.upsert_node(_node("fact:b", "Changed substantive summary"))
    repo.upsert_node(_node("fact:c"))
    repo.replace_nodes([_node("fact:a"), _node("fact:c")])

    lines = _lines(repo)
    assert lines.count(BROKEN) == 1
    assert [json.loads(line)["id"] for line in lines if line != BROKEN] == ["fact:a", "fact:c"]
    assert any("invalid JSON" in error for error in MemoryValidator(repo.config).validate_nodes())


def test_append_after_interrupted_write_keeps_new_row(tmp_path: Path) -> None:
    path = tmp_path / "events.jsonl"
    path.write_text('{"event": "ok"}\n{"event": "cut', encoding="utf-8")
    storage = FileSystemMemoryStorage()
    storage.append_jsonl(path, {"event": "new"})
    assert storage.load_jsonl(path) == [{"event": "ok"}, {"event": "new"}]


def test_clean_file_format_is_unchanged(tmp_path: Path) -> None:
    path = tmp_path / "rows.jsonl"
    storage = FileSystemMemoryStorage()
    storage.append_jsonl(path, {"n": 1})
    storage.append_jsonl(path, {"n": 2})
    storage.save_jsonl(path, storage.load_jsonl(path))
    assert path.read_text(encoding="utf-8") == '{"n": 1}\n{"n": 2}\n'

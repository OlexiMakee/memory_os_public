"""Upgrading or rebuilding the SQLite index never loses rows silently."""

from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest

from memory_os import MemoryOS, MemoryOSConfig
from memory_os.cli import main
from memory_os.core.core import SCHEMA_VERSION
from memory_os.core.patch import RelationPatchStore
from memory_os.core.repository import MemoryRepository
from memory_os.core.storage import FileSystemMemoryStorage

# The graph tables as commit 11312ea created them.
_UNKEYED_SCHEMA = """
CREATE TABLE graph_nodes (id TEXT NOT NULL, type TEXT NOT NULL, summary TEXT NOT NULL, status TEXT, freshness TEXT,
    trust TEXT, tags TEXT, valid_from TEXT DEFAULT (datetime('now', 'localtime')), valid_to TEXT);
CREATE INDEX idx_graph_nodes_id ON graph_nodes(id);
CREATE INDEX idx_graph_nodes_type ON graph_nodes(type);
CREATE VIRTUAL TABLE graph_nodes_fts USING fts5(id UNINDEXED, type, summary, content="graph_nodes", content_rowid="rowid");
CREATE TRIGGER graph_nodes_ai AFTER INSERT ON graph_nodes BEGIN
    INSERT INTO graph_nodes_fts(rowid, id, type, summary) VALUES (new.rowid, new.id, new.type, new.summary);
END;
INSERT INTO graph_nodes (id, type, summary, valid_from, valid_to) VALUES
    ('fact:a', 'fact', 'alpha outdated', '2026-06-01', '2026-06-02'),
    ('fact:a', 'fact', 'alpha current', '2026-06-02', NULL),
    ('rule:db-only', 'rule', 'only in the database', '2026-06-01', NULL),
    ('fact:closed', 'fact', 'closed first', '2026-06-01', '2026-06-02'),
    ('fact:closed', 'fact', 'closed last', '2026-06-02', '2026-06-03');
"""


def _query(db: Path, sql: str) -> list[tuple]:
    with closing(sqlite3.connect(db)) as conn:
        return conn.execute(sql).fetchall()


def _script(db: Path, sql: str) -> None:
    with closing(sqlite3.connect(db)) as conn:
        conn.executescript(sql)


def _unkeyed_db(db: Path, version: int) -> None:
    _script(db, _UNKEYED_SCHEMA)
    if version:
        # Later releases extended the table and stamped the version without rebuilding it.
        _script(db, f"""
            ALTER TABLE graph_nodes ADD COLUMN access_count INTEGER DEFAULT 0;
            ALTER TABLE graph_nodes ADD COLUMN last_accessed TEXT DEFAULT '';
            UPDATE graph_nodes SET access_count = 7 WHERE id = 'rule:db-only';
            PRAGMA user_version = {version};
        """)


@pytest.mark.parametrize("version", [0, 2])
def test_table_without_a_key_is_rebuilt_with_every_row(tmp_path: Path, version: int) -> None:
    db = tmp_path / "old.db"
    _unkeyed_db(db, version)

    index = MemoryOS(db_path=str(db))

    assert _query(db, "PRAGMA user_version") == [(SCHEMA_VERSION,)]
    assert _query(db, "SELECT name FROM pragma_table_info('graph_nodes') WHERE pk") == [("id",)]
    assert _query(db, "SELECT id, summary, valid_from, valid_to, access_count FROM graph_nodes ORDER BY id") == [
        ("fact:a", "alpha current", "2026-06-02", None, 0),
        ("fact:closed", "closed last", "2026-06-02", "2026-06-03", 0),
        ("rule:db-only", "only in the database", "2026-06-01", None, 7 if version else 0),
    ]
    assert _query(db, "SELECT id, summary FROM graph_nodes_history ORDER BY id") == [
        ("fact:a", "alpha outdated"), ("fact:closed", "closed first"),
    ]
    assert [row["id"] for row in index.search_graph_nodes("alpha")] == ["fact:a"]
    assert index.search_graph_nodes("outdated") == []
    index.insert_graph_node("fact:a", "fact", "renamed")
    assert index.search_graph_nodes("alpha") == []
    assert [row["id"] for row in index.search_graph_nodes("renamed")] == ["fact:a"]


def test_keyed_table_without_validity_columns_is_upgraded(tmp_path: Path) -> None:
    db = tmp_path / "older.db"
    _script(db, """
        CREATE TABLE graph_nodes (id TEXT PRIMARY KEY, type TEXT NOT NULL, summary TEXT NOT NULL,
            status TEXT, freshness TEXT, trust TEXT, tags TEXT);
        INSERT INTO graph_nodes (id, type, summary) VALUES ('fact:a', 'fact', 'kept');
    """)
    assert [row["id"] for row in MemoryOS(db_path=str(db)).search_graph_nodes("kept")] == ["fact:a"]
    assert _query(db, "SELECT name FROM sqlite_master WHERE name = 'graph_nodes_history'") == []


def test_failed_upgrade_leaves_the_database_as_it_was(tmp_path: Path) -> None:
    db = tmp_path / "old.db"
    _unkeyed_db(db, 2)
    # Tables are upgraded in order; a view under the name of the last one stops the upgrade after graph_nodes.
    _script(db, "CREATE VIEW graph_edges AS SELECT 1 AS source, 2 AS target, 3 AS type;")
    state = ("SELECT type, name, sql FROM sqlite_master ORDER BY name", "SELECT rowid, * FROM graph_nodes",
             "PRAGMA user_version")
    before = [_query(db, sql) for sql in state]

    with pytest.raises(sqlite3.OperationalError):
        MemoryOS(db_path=str(db))

    assert [_query(db, sql) for sql in state] == before


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]):
    def run(*argv: str) -> tuple[int, str, str]:
        monkeypatch.setattr(sys, "argv", ["memory_os", "--root", str(tmp_path), *argv])
        monkeypatch.setenv("MEMORY_OS_CONFIG_PATH", "")
        code = main()
        captured = capsys.readouterr()
        return code, captured.out, captured.err

    assert run("init")[0] == 0
    return run


@pytest.fixture
def repo(project, tmp_path: Path) -> MemoryRepository:
    repo = MemoryRepository(FileSystemMemoryStorage(), MemoryOSConfig(str(tmp_path / "memory_os.config.json")))
    repo.replace_nodes([_node("fact:one"), _node("fact:two")])
    repo.replace_edges([_edge("fact:one", "fact:two")])
    return repo


def _node(node_id: str) -> dict:
    return {"id": node_id, "type": "fact", "summary": f"summary of {node_id}", "status": "verified", "trust": "verified"}


def _edge(source: str, target: str) -> dict:
    return {"source": source, "target": target, "type": "relates_to"}


def _add_db_only_rows(db: Path) -> None:
    _script(db, """
        INSERT INTO graph_nodes (id, type, summary) VALUES ('rule:db-only', 'rule', 'Only in the database');
        INSERT INTO graph_edges (source, target, type) VALUES ('rule:db-only', 'fact:one', 'relates_to');
    """)


def _node_ids(db: Path) -> set[str]:
    return {row[0] for row in _query(db, "SELECT id FROM graph_nodes")}


def _edge_pairs(db: Path) -> set[tuple]:
    return set(_query(db, "SELECT source, target FROM graph_edges"))


@pytest.mark.parametrize("version", [0, 2])
def test_write_works_in_a_project_with_an_unkeyed_database(project, tmp_path: Path, version: int) -> None:
    db = tmp_path / "memory" / "memory_os.db"
    db.unlink(missing_ok=True)
    _unkeyed_db(db, version)
    assert project("memory", "write", "--id", "fact:one", "--summary", "Example fact one")[0] == 0
    assert "fact:one" in (tmp_path / "memory" / "nodes.jsonl").read_text(encoding="utf-8")
    assert {"fact:one", "rule:db-only"} <= _node_ids(db)


def test_sync_restores_edges_that_only_the_file_has(project, repo: MemoryRepository) -> None:
    db = repo.config.db_path
    _script(db, "DELETE FROM graph_edges; DELETE FROM graph_nodes;")
    assert project("sync")[0] == 0
    assert _node_ids(db) == {"fact:one", "fact:two"}
    assert _edge_pairs(db) == {("fact:one", "fact:two")}


def test_sync_lists_and_keeps_database_only_rows_until_told_to_delete(project, repo: MemoryRepository) -> None:
    db = repo.config.db_path
    _add_db_only_rows(db)
    _script(db, "DELETE FROM graph_nodes WHERE id = 'fact:two'")

    code, out, err = project("sync")
    assert (code, out) == (1, "")
    assert "rule:db-only" in err and "rule:db-only --relates_to--> fact:one" in err
    assert _node_ids(db) == {"fact:one", "fact:two", "rule:db-only"}, "file rows are synced even so"
    assert len(_edge_pairs(db)) == 2

    code, out, _ = project("sync", "--json")
    report = json.loads(out)
    assert code == 1 and report["ok"] is False
    assert [n["id"] for n in report["db_only"]["nodes"]] == ["rule:db-only"]
    assert report["db_only"]["edges"] == [_edge("rule:db-only", "fact:one")]

    assert project("sync", "--delete-db-only")[0] == 0
    assert _node_ids(db) == {"fact:one", "fact:two"}
    assert _edge_pairs(db) == {("fact:one", "fact:two")}
    assert project("sync")[0] == 0


def test_replacing_the_graph_deletes_only_what_the_patch_removed(repo: MemoryRepository) -> None:
    db = repo.config.db_path
    _add_db_only_rows(db)

    repo.replace_edges([])
    repo.replace_nodes([_node("fact:one"), _node("fact:three")])

    assert _node_ids(db) == {"fact:one", "fact:three", "rule:db-only"}
    assert _edge_pairs(db) == {("rule:db-only", "fact:one")}


def test_uncompacted_replacement_also_deletes_only_what_it_removed(repo: MemoryRepository) -> None:
    db = repo.config.db_path
    _add_db_only_rows(db)
    for operation, field, rows in (("replace_edges", "edges", []), ("replace_nodes", "nodes", [_node("fact:one")])):
        assert repo.apply_patch(repo._make_patch(operation=operation, target="", payload={field: rows}))
    assert _node_ids(db) == {"fact:one", "rule:db-only"}
    assert _edge_pairs(db) == {("rule:db-only", "fact:one")}


def test_rolling_back_a_batch_leaves_no_rows_behind(repo: MemoryRepository) -> None:
    store = RelationPatchStore(repo)
    nodes = [n.to_dict() for n in repo.get_local_nodes()] + [_node("fact:three"), _node("fact:four")]
    patch_id = store.propose(repo._make_patch(operation="replace_nodes", target="memory/nodes.jsonl", payload={"nodes": nodes}))
    assert store.apply(patch_id) and "fact:four" in _node_ids(repo.config.db_path)
    assert store.rollback(patch_id)
    assert _node_ids(repo.config.db_path) == {"fact:one", "fact:two"}
    assert repo.sync_sqlite().count == 0


def test_duplicate_ids_in_the_file_do_not_break_sync(repo: MemoryRepository) -> None:
    path = repo.config.memory_dir / "nodes.jsonl"
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(json.dumps({**_node("fact:one"), "summary": "later duplicate"}) + "\n")
    assert repo.sync_sqlite().count == 0
    assert _query(repo.config.db_path, "SELECT summary FROM graph_nodes WHERE id = 'fact:one'") == [("summary of fact:one",)]


def test_failed_indexing_says_that_the_write_was_saved(repo: MemoryRepository) -> None:
    db = repo.config.db_path
    _script(db, "CREATE TRIGGER broken BEFORE INSERT ON graph_nodes BEGIN SELECT RAISE(ABORT, 'index trouble'); END;")

    # A real process: the logger keeps the stderr it was created with, which capsys does not see.
    done = subprocess.run(
        [sys.executable, "-m", "memory_os", "--root", str(repo.config.root_dir), "memory", "write",
         "--id", "fact:new", "--summary", "Saved anyway", "--relates-to", "fact:one"],
        capture_output=True, encoding="utf-8",
    )

    assert done.returncode == 1
    assert all(text in done.stderr for text in ("is saved", "index trouble", "memory_os sync")), done.stderr
    assert "fact:new" in {n.id for n in repo.get_local_nodes()}
    assert "fact:new" in {e.source for e in repo.get_edges()}, "the rest of the command still runs"

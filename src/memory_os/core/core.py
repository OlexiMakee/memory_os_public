import sqlite3
import time
from pathlib import Path
from typing import Any

from memory_os.core.exceptions import SchemaVersionError
from memory_os.core.interfaces import IMemoryOSConfig
from memory_os.core.logger import get_logger

logger = get_logger(__name__)

# Stored in PRAGMA user_version. Raise it with every change to the tables below and
# migrate older databases in init_db; 0 is any database from before versioning.
SCHEMA_VERSION = 3

GRAPH_NODE_COLUMNS = (
    "id", "type", "summary", "status", "freshness", "trust", "tags",
    "valid_from", "valid_to", "access_count", "last_accessed",
)

# An indexed row is live by definition, so a leftover valid_to from an old database is cleared.
UPSERT_GRAPH_NODE = """
    INSERT INTO graph_nodes (id, type, summary, status, freshness, trust, tags)
    VALUES (?, ?, ?, ?, ?, ?, ?)
    ON CONFLICT(id) DO UPDATE SET
        type = excluded.type,
        summary = excluded.summary,
        status = excluded.status,
        freshness = excluded.freshness,
        trust = excluded.trust,
        tags = excluded.tags,
        valid_to = NULL
"""


def check_schema_version(conn: sqlite3.Connection, source: object) -> int:
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version > SCHEMA_VERSION:
        raise SchemaVersionError(
            f"{source} has schema version {version}, this memory_os supports up to {SCHEMA_VERSION}; upgrade memory_os"
        )
    return version


def _is_read_only_error(exc: sqlite3.OperationalError) -> bool:
    # The low byte is the primary code; the rest says which file or directory is not writable.
    return exc.sqlite_errorcode & 0xFF in (sqlite3.SQLITE_READONLY, sqlite3.SQLITE_CANTOPEN)


def _set_aside_old_graph_nodes(conn: sqlite3.Connection) -> bool:
    """Rename a graph_nodes table with an outdated shape to graph_nodes_old, so the current one can be created.

    Early releases created it without a primary key on id (every update appended a row and closed
    the previous one with valid_to) or without the valid_* columns; ALTER TABLE cannot add either.
    """
    for trigger in ("graph_nodes_ai", "graph_nodes_ad", "graph_nodes_au"):
        conn.execute(f"DROP TRIGGER IF EXISTS {trigger}")
    conn.execute("DROP TABLE IF EXISTS graph_nodes_fts")
    columns = {row["name"]: row["pk"] for row in conn.execute("PRAGMA table_info(graph_nodes)")}
    if not columns or (columns["id"] and set(columns) >= set(GRAPH_NODE_COLUMNS)):
        return False
    conn.execute("ALTER TABLE graph_nodes RENAME TO graph_nodes_old")
    return True


def _copy_old_graph_nodes(conn: sqlite3.Connection) -> None:
    """Move rows from graph_nodes_old: the live version of each id to graph_nodes, the others to graph_nodes_history."""
    old_columns = {row["name"] for row in conn.execute("PRAGMA table_info(graph_nodes_old)")}
    live_first = "valid_to IS NULL DESC, " if "valid_to" in old_columns else ""
    conn.execute(f"""
        CREATE TEMP TABLE current_versions AS
        SELECT version FROM (
            SELECT rowid AS version, ROW_NUMBER() OVER (PARTITION BY id ORDER BY {live_first}rowid DESC) AS position
            FROM graph_nodes_old
        ) WHERE position = 1
    """)
    columns = ", ".join(name for name in GRAPH_NODE_COLUMNS if name in old_columns)
    conn.execute(f"""
        INSERT INTO graph_nodes ({columns})
        SELECT {columns} FROM graph_nodes_old WHERE rowid IN (SELECT version FROM current_versions) ORDER BY rowid
    """)
    superseded = "FROM graph_nodes_old WHERE rowid NOT IN (SELECT version FROM current_versions)"
    count = conn.execute(f"SELECT COUNT(*) {superseded}").fetchone()[0]
    if count:
        conn.execute(f"CREATE TABLE graph_nodes_history AS SELECT * {superseded} ORDER BY rowid")
        logger.info(f"Database upgrade: moved {count} superseded node version(s) to table graph_nodes_history.")
    conn.execute("DROP TABLE current_versions")
    conn.execute("DROP TABLE graph_nodes_old")


def open_search_index(config: IMemoryOSConfig) -> "MemoryOS | None":
    """The SQLite index, or None where it may not be created or upgraded: a checkout mounted read-only."""
    try:
        return MemoryOS(config)
    except PermissionError:
        pass
    except sqlite3.OperationalError as exc:
        if not _is_read_only_error(exc):
            raise
    return None


class MemoryOS:
    """Core orchestrator for Memory OS. Handles DB initialization and connection management."""

    def __init__(self, config: IMemoryOSConfig | None = None, db_path: str | None = None):
        explicit_config = config is not None
        if config is None:
            # We delay import to avoid circular dependencies
            from memory_os.core.config import MemoryOSConfig
            config = MemoryOSConfig()

        if db_path is None:
            self.db_path = config.db_path
        elif explicit_config:
            # An explicit db_path alongside an explicit config must still
            # resolve under config.root_dir — otherwise this constructor
            # reintroduces the exact path escape MemoryOSConfig.db_path's
            # confine_to_root() already rejects for the normal config-driven
            # path. With no config passed at all there's no established
            # root the caller is escaping, so a standalone db_path (used by
            # tests/utilities that want a throwaway DB unrelated to any
            # project) is left unconfined.
            from memory_os.core.safe_id import confine_to_root
            self.db_path = confine_to_root(db_path, config.root_dir)
        else:
            self.db_path = Path(db_path)

        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.init_db()

    def get_connection(self) -> sqlite3.Connection:
        """Get a rollback-journal connection to the isolated SQLite index."""
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def optimize_db(self) -> None:
        """Optimize SQLite indexes and reclaim free pages."""
        conn = self.get_connection()
        try:
            for table in ("memories_fts", "graph_nodes_fts"):
                conn.execute(f"INSERT INTO {table}({table}) VALUES('optimize')")
            conn.execute("ANALYZE")
            conn.commit()
            conn.execute("VACUUM")
        finally:
            conn.close()

    def init_db(self):
        """Create missing tables and upgrade older ones, all or nothing."""
        conn = self.get_connection()
        try:
            if check_schema_version(conn, self.db_path) == SCHEMA_VERSION:
                # The version is written last, so the schema is complete. Even no-op DDL needs
                # write access, which would make a read-only project unsearchable.
                return
            # sqlite3 opens no transaction for DDL by itself: without this a failure would leave half an upgrade.
            conn.execute("BEGIN IMMEDIATE")
            if check_schema_version(conn, self.db_path) == SCHEMA_VERSION:
                return  # another process finished the upgrade while this one waited for the lock
            conn.execute("""
                CREATE TABLE IF NOT EXISTS memory_os_telemetry (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    prompt_name TEXT NOT NULL,
                    prompt_version TEXT NOT NULL,
                    prompt_hash TEXT NOT NULL,
                    provider_id TEXT NOT NULL,
                    model_id TEXT NOT NULL,
                    input_tokens INTEGER DEFAULT 0,
                    output_tokens INTEGER DEFAULT 0,
                    cached_tokens INTEGER DEFAULT 0,
                    latency_ms INTEGER DEFAULT 0,
                    cost REAL DEFAULT 0.0,
                    status TEXT NOT NULL,
                    created_at TEXT DEFAULT (datetime('now')),
                    run_id TEXT NOT NULL DEFAULT ''
                )
            """)
            conn.execute("CREATE INDEX IF NOT EXISTS idx_telemetry_name_ver ON memory_os_telemetry(prompt_name, prompt_version)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_telemetry_created ON memory_os_telemetry(created_at)")
            
            # Isolated memories table
            conn.execute("""
                CREATE TABLE IF NOT EXISTS memories (
                    id TEXT PRIMARY KEY,
                    type TEXT NOT NULL,
                    content TEXT NOT NULL,
                    summary TEXT,
                    importance REAL DEFAULT 0.0,
                    timestamp INTEGER NOT NULL
                )
            """)
            conn.execute("CREATE INDEX IF NOT EXISTS idx_memories_type ON memories(type)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_memories_importance ON memories(importance DESC)")
            
            # FTS5 Virtual Table for full-text search
            conn.execute("""
                CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(
                    id UNINDEXED,
                    content,
                    summary,
                    content="memories",
                    content_rowid="rowid"
                )
            """)
            
            # Create triggers to keep FTS index synced
            conn.execute("""
                CREATE TRIGGER IF NOT EXISTS memories_ai AFTER INSERT ON memories BEGIN
                    INSERT INTO memories_fts(rowid, id, content, summary)
                    VALUES (new.rowid, new.id, new.content, new.summary);
                END;
            """)
            conn.execute("""
                CREATE TRIGGER IF NOT EXISTS memories_ad AFTER DELETE ON memories BEGIN
                    INSERT INTO memories_fts(memories_fts, rowid, id, content, summary)
                    VALUES('delete', old.rowid, old.id, old.content, old.summary);
                END;
            """)
            conn.execute("""
                CREATE TRIGGER IF NOT EXISTS memories_au AFTER UPDATE ON memories BEGIN
                    INSERT INTO memories_fts(memories_fts, rowid, id, content, summary)
                    VALUES('delete', old.rowid, old.id, old.content, old.summary);
                    INSERT INTO memories_fts(rowid, id, content, summary)
                    VALUES (new.rowid, new.id, new.content, new.summary);
                END;
            """)
            
            # Algorithm Performance table
            conn.execute("""
                CREATE TABLE IF NOT EXISTS memory_os_performance (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    algorithm_name TEXT NOT NULL,
                    duration_ms INTEGER NOT NULL,
                    metadata TEXT,
                    created_at TEXT DEFAULT (datetime('now')),
                    run_id TEXT NOT NULL DEFAULT ''
                )
            """)
            conn.execute("CREATE INDEX IF NOT EXISTS idx_performance_name ON memory_os_performance(algorithm_name)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_performance_created ON memory_os_performance(created_at)")

            # Version 2: telemetry rows name the run that produced them.
            for table in ("memory_os_telemetry", "memory_os_performance"):
                columns = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
                if "run_id" not in columns:
                    conn.execute(f"ALTER TABLE {table} ADD COLUMN run_id TEXT NOT NULL DEFAULT ''")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_telemetry_run ON memory_os_telemetry(run_id)")
            
            # Graph Nodes
            # Version 3: id is always the primary key.
            has_old_nodes = _set_aside_old_graph_nodes(conn)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS graph_nodes (
                    id TEXT PRIMARY KEY,
                    type TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    status TEXT,
                    freshness TEXT,
                    trust TEXT,
                    tags TEXT,
                    valid_from TEXT DEFAULT (datetime('now', 'localtime')),
                    valid_to TEXT,
                    access_count INTEGER DEFAULT 0,
                    last_accessed TEXT DEFAULT ''
                )
            """)
            if has_old_nodes:
                _copy_old_graph_nodes(conn)
            conn.execute("CREATE INDEX IF NOT EXISTS idx_graph_nodes_type ON graph_nodes(type)")
            
            # Graph Nodes FTS
            conn.execute("""
                CREATE VIRTUAL TABLE IF NOT EXISTS graph_nodes_fts USING fts5(
                    id UNINDEXED,
                    type UNINDEXED,
                    summary,
                    content="graph_nodes",
                    content_rowid="rowid"
                )
            """)
            
            conn.execute("INSERT INTO graph_nodes_fts(graph_nodes_fts) VALUES('rebuild')")
            conn.execute("""
                CREATE TRIGGER IF NOT EXISTS graph_nodes_ai AFTER INSERT ON graph_nodes BEGIN
                    INSERT INTO graph_nodes_fts(rowid, id, type, summary)
                    VALUES (new.rowid, new.id, new.type, new.summary);
                END;
            """)
            conn.execute("""
                CREATE TRIGGER IF NOT EXISTS graph_nodes_ad AFTER DELETE ON graph_nodes BEGIN
                    INSERT INTO graph_nodes_fts(graph_nodes_fts, rowid, id, type, summary)
                    VALUES('delete', old.rowid, old.id, old.type, old.summary);
                END;
            """)
            conn.execute("""
                CREATE TRIGGER IF NOT EXISTS graph_nodes_au AFTER UPDATE ON graph_nodes BEGIN
                    INSERT INTO graph_nodes_fts(graph_nodes_fts, rowid, id, type, summary)
                    VALUES('delete', old.rowid, old.id, old.type, old.summary);
                    INSERT INTO graph_nodes_fts(rowid, id, type, summary)
                    VALUES (new.rowid, new.id, new.type, new.summary);
                END;
            """)
            
            # Graph Edges
            conn.execute("""
                CREATE TABLE IF NOT EXISTS graph_edges (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    source TEXT NOT NULL,
                    target TEXT NOT NULL,
                    type TEXT NOT NULL,
                    valid_from TEXT DEFAULT (datetime('now', 'localtime')),
                    valid_to TEXT,
                    UNIQUE(source, target, type)
                )
            """)
            conn.execute("CREATE INDEX IF NOT EXISTS idx_graph_edges_source ON graph_edges(source)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_graph_edges_target ON graph_edges(target)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_graph_edges_type ON graph_edges(type)")
            
            conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            conn.commit()
        finally:
            conn.close()

    def add_or_update_memory(self, memory_id: str, mem_type: str, content: str, 
                             summary: str | None = None, importance: float = 0.0, 
                             timestamp: int | None = None) -> None:
        """Add a memory or update it if it exists by id."""
        if timestamp is None:
            timestamp = int(time.time())
        conn = self.get_connection()
        try:
            conn.execute("""
                INSERT INTO memories (id, type, content, summary, importance, timestamp)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    type = excluded.type,
                    content = excluded.content,
                    summary = excluded.summary,
                    importance = excluded.importance,
                    timestamp = excluded.timestamp
            """, (memory_id, mem_type, content, summary, importance, timestamp))
            conn.commit()
        finally:
            conn.close()

    def get_memories(self, limit: int = 50) -> list[dict[str, Any]]:
        """Retrieve memories sorted by importance and timestamp descending."""
        conn = self.get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute("SELECT id, type, content, summary, importance, timestamp FROM memories ORDER BY importance DESC, timestamp DESC LIMIT ?", (limit,))
            return [dict(row) for row in cursor.fetchall()]
        finally:
            conn.close()

    def search_memories(self, query: str, limit: int = 20) -> list[dict[str, Any]]:
        """Full-text search across memories using FTS5."""
        conn = self.get_connection()
        try:
            cursor = conn.cursor()
            # rank is the BM25 score provided by FTS5, lower is better. We sort by rank (relevance) and then importance.
            cursor.execute("""
                SELECT m.id, m.type, m.content, m.summary, m.importance, m.timestamp
                FROM memories_fts fts
                JOIN memories m ON m.rowid = fts.rowid
                WHERE memories_fts MATCH ?
                ORDER BY fts.rank, m.importance DESC
                LIMIT ?
            """, (query, limit))
            return [dict(row) for row in cursor.fetchall()]
        finally:
            conn.close()

    def search_graph_nodes(self, query: str, limit: int = 100) -> list[dict[str, Any]]:
        """Full-text search across graph_nodes using FTS5."""
        conn = self.get_connection()
        try:
            cursor = conn.cursor()
            # FTS5 matches using BM25 rank. 
            cursor.execute("""
                SELECT g.id, g.type, g.summary, g.status, g.freshness, g.trust, g.tags, g.valid_from, g.valid_to, fts.rank
                FROM graph_nodes_fts fts
                JOIN graph_nodes g ON g.rowid = fts.rowid
                WHERE graph_nodes_fts MATCH ?
                ORDER BY fts.rank ASC
                LIMIT ?
            """, (query, limit))
            
            results = []
            for row in cursor.fetchall():
                node_dict = dict(row)
                # Parse tags back into a list if present
                tags_str = node_dict.get('tags')
                if tags_str:
                    node_dict['tags'] = [t.strip() for t in tags_str.split(',') if t.strip()]
                else:
                    node_dict['tags'] = []
                
                # FTS5 rank is highly negative (e.g. -3.5, -0.4). Convert to a positive score so higher is better
                # Lower rank = better match in FTS5
                rank_val = node_dict.pop('rank', 0.0)
                node_dict['search_score'] = abs(rank_val) if rank_val < 0 else 1.0 / (rank_val + 1.0)
                
                results.append(node_dict)
            return results
        except sqlite3.OperationalError as e:
            # Handle empty index or bad query gracefully
            if "fts5" in str(e).lower() or "syntax error" in str(e).lower():
                return []
            raise
        finally:
            conn.close()

    def insert_graph_node(self, node_id: str, node_type: str, summary: str, status: str | None = None, freshness: str | None = None, trust: str | None = None, tags: str | None = None) -> None:
        """Insert or update a node in the graph index."""
        conn = self.get_connection()
        try:
            conn.execute(UPSERT_GRAPH_NODE, (node_id, node_type, summary, status, freshness, trust, tags))
            conn.commit()
        finally:
            conn.close()

    def insert_graph_edge(self, source: str, target: str, edge_type: str) -> None:
        conn = self.get_connection()
        try:
            conn.execute(
                "INSERT OR REPLACE INTO graph_edges (source, target, type) VALUES (?, ?, ?)",
                (source, target, edge_type)
            )
            conn.commit()
        finally:
            conn.close()

    def delete_graph_node(self, node_id: str) -> None:
        conn = self.get_connection()
        try:
            conn.execute("DELETE FROM graph_nodes WHERE id = ?", (node_id,))
            conn.commit()
        finally:
            conn.close()

    def delete_graph_edge(self, source: str, target: str, edge_type: str) -> None:
        conn = self.get_connection()
        try:
            conn.execute(
                "DELETE FROM graph_edges WHERE source = ? AND target = ? AND type = ?",
                (source, target, edge_type),
            )
            conn.commit()
        finally:
            conn.close()

    def get_graph_node_summaries(self, node_ids: list[str] | None = None) -> dict[str, str]:
        """Return {node_id: summary} for the given ids, or every indexed node if node_ids is None."""
        conn = self.get_connection()
        try:
            cursor = conn.cursor()
            if node_ids is None:
                cursor.execute("SELECT id, summary FROM graph_nodes")
            else:
                if not node_ids:
                    return {}
                placeholders = ",".join(["?"] * len(node_ids))
                cursor.execute(f"SELECT id, summary FROM graph_nodes WHERE id IN ({placeholders})", list(node_ids))
            return {row[0]: row[1] for row in cursor.fetchall()}
        except sqlite3.Error:
            return {}
        finally:
            conn.close()

    def index_node(self, node: Any) -> None:
        """Called by MemoryRepository to mirror nodes into SQLite."""
        tags_str = ",".join(node.tags) if node.tags else None
        self.insert_graph_node(
            node_id=node.id,
            node_type=node.type,
            summary=node.summary,
            status=node.status,
            freshness=node.freshness,
            trust=node.trust,
            tags=tags_str
        )

    def index_edge(self, edge: Any) -> None:
        """Called by MemoryRepository to mirror edges into SQLite."""
        self.insert_graph_edge(
            source=edge.source,
            target=edge.target,
            edge_type=edge.type
        )

    def log_node_access(self, node_ids: list[str]) -> None:
        """Increment access_count and update last_accessed for the given nodes."""
        if not node_ids:
            return
            
        conn = self.get_connection()
        try:
            placeholders = ",".join(["?"] * len(node_ids))
            conn.execute(f"""
                UPDATE graph_nodes 
                SET access_count = access_count + 1,
                    last_accessed = CURRENT_TIMESTAMP
                WHERE id IN ({placeholders})
            """, node_ids)
            conn.commit()
        except sqlite3.OperationalError as exc:
            # Usage counters are not worth failing a search in a read-only project.
            if not _is_read_only_error(exc):
                raise
        finally:
            conn.close()

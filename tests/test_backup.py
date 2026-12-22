import json
import sqlite3
import zipfile
from contextlib import closing
from pathlib import Path

import pytest

from memory_os import MemoryOS, MemoryOSConfig
from memory_os.core.core import SCHEMA_VERSION
from memory_os.core.exceptions import ConfigInvalidError, SchemaVersionError
from memory_os.modules.backup import MANIFEST, BackupError, MemoryBackup


@pytest.fixture
def config(tmp_path: Path) -> MemoryOSConfig:
    path = tmp_path / "memory_os.config.json"
    path.write_text('{"version": "0.2"}', encoding="utf-8")
    config = MemoryOSConfig(str(path))
    config.memory_dir.mkdir()
    _nodes(config).write_text('{"id": "fact:a"}\nnot json\n', encoding="utf-8")
    MemoryOS(config).insert_graph_node("fact:a", "fact", "first")
    return config


def _nodes(config: MemoryOSConfig) -> Path:
    return config.memory_dir / "nodes.jsonl"


def _summary(config: MemoryOSConfig) -> str:
    with closing(sqlite3.connect(config.db_path)) as conn:
        return conn.execute("SELECT summary FROM graph_nodes WHERE id = 'fact:a'").fetchone()[0]


def _set_version(db: Path, version: int) -> None:
    with closing(sqlite3.connect(db)) as conn:
        conn.execute(f"PRAGMA user_version = {version}")
        conn.commit()


def test_restore_returns_files_and_database_to_the_backed_up_state(config: MemoryOSConfig) -> None:
    backup = MemoryBackup(config)
    saved = Path(backup.create()["path"])
    original = _nodes(config).read_bytes()
    _nodes(config).write_text("{}\n", encoding="utf-8")
    (config.memory_dir / "edges.jsonl").write_text("{}\n", encoding="utf-8")
    other_space = config.memory_dir / "persona" / "nodes.jsonl"
    other_space.parent.mkdir()
    other_space.write_text("{}\n", encoding="utf-8")
    MemoryOS(config).insert_graph_node("fact:a", "fact", "second")

    planned = backup.restore(saved, dry_run=True)
    assert planned["removed"] == ["memory/edges.jsonl"] and _summary(config) == "second"

    report = backup.restore(saved)
    assert _nodes(config).read_bytes() == original, "unparsable lines survive too"
    assert not (config.memory_dir / "edges.jsonl").exists()
    assert other_space.exists()
    assert _summary(config) == "first"

    backup.restore(Path(report["previous_state"]))
    assert _summary(config) == "second"
    assert (config.memory_dir / "edges.jsonl").exists()


def _rewrite(source: Path, target: Path, change) -> Path:
    with zipfile.ZipFile(source) as archive:
        content = {name: archive.read(name) for name in archive.namelist()}
    manifest = json.loads(content[MANIFEST])
    change(manifest, content)
    content[MANIFEST] = json.dumps(manifest).encode()
    with zipfile.ZipFile(target, "w") as archive:
        for name, data in content.items():
            archive.writestr(name, data)
    return target


def _tamper(manifest, content):
    content["memory/nodes.jsonl"] = b"changed"


def _escape(manifest, content):
    manifest["files"]["../evil.jsonl"] = manifest["files"]["memory/nodes.jsonl"]
    content["../evil.jsonl"] = content["memory/nodes.jsonl"]


def _foreign_file(manifest, content):
    manifest["files"]["AGENTS.md"] = manifest["files"]["memory/nodes.jsonl"]
    content["AGENTS.md"] = content["memory/nodes.jsonl"]


def _other_space(manifest, content):
    manifest["space"] = "persona"


def _newer_format(manifest, content):
    manifest["format"] = 99


@pytest.mark.parametrize(("change", "message"), [
    (_tamper, "checksum"),
    (_escape, "does not belong"),
    (_foreign_file, "does not belong"),
    (_other_space, "space"),
    (_newer_format, "format"),
])
def test_bad_backup_is_rejected_before_anything_changes(config, tmp_path: Path, change, message: str) -> None:
    backup = MemoryBackup(config)
    bad = _rewrite(Path(backup.create()["path"]), tmp_path / "bad.zip", change)
    before = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    with pytest.raises(BackupError, match=message):
        backup.verify(bad)
    with pytest.raises(BackupError, match=message):
        backup.restore(bad)
    assert {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()} == before


def test_not_an_archive_and_existing_output(config: MemoryOSConfig, tmp_path: Path) -> None:
    junk = tmp_path / "junk.zip"
    junk.write_text("junk", encoding="utf-8")
    with pytest.raises(BackupError, match="not a readable"):
        MemoryBackup(config).verify(junk)
    with pytest.raises(BackupError, match="already exists"):
        MemoryBackup(config).create(junk)
    assert junk.read_text(encoding="utf-8") == "junk"


def test_unversioned_database_is_migrated_and_keeps_its_rows(tmp_path: Path) -> None:
    db = tmp_path / "old.db"
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("CREATE TABLE graph_nodes (id TEXT PRIMARY KEY, type TEXT NOT NULL, summary TEXT NOT NULL, "
                     "status TEXT, freshness TEXT, trust TEXT, tags TEXT, valid_from TEXT, valid_to TEXT)")
        conn.execute("INSERT INTO graph_nodes (id, type, summary) VALUES ('fact:a', 'fact', 'kept')")
        conn.commit()
    MemoryOS(db_path=str(db))
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
        assert conn.execute("SELECT summary, access_count FROM graph_nodes").fetchone() == ("kept", 0)


def test_newer_database_is_refused_untouched(config: MemoryOSConfig) -> None:
    _set_version(config.db_path, SCHEMA_VERSION + 1)
    before = config.db_path.read_bytes()
    with pytest.raises(SchemaVersionError, match="upgrade memory_os"):
        MemoryOS(config)
    assert config.db_path.read_bytes() == before


def _old_backups(config: MemoryOSConfig, count: int) -> list[Path]:
    folder = config.memory_dir / "backups"
    folder.mkdir(exist_ok=True)
    paths = [folder / f"memory-2020010{day}T000000000000Z.zip" for day in range(1, count + 1)]
    for path in paths:
        path.write_text("old", encoding="utf-8")
    return paths


def test_rotation_keeps_the_newest_and_every_file_it_did_not_name(config: MemoryOSConfig) -> None:
    config.data["backup_keep"] = 2
    old = _old_backups(config, 3)
    named = [old[0].with_name(name) for name in ("memory-before-upgrade.zip", "memory-20200101T000000000000Z.zip.keep")]
    for path in named:
        path.write_text("mine", encoding="utf-8")

    explicit = MemoryBackup(config).create(old[0].with_name("explicit.zip"))
    assert explicit["rotated"] == [] and all(p.exists() for p in old)

    report = MemoryBackup(config).create()
    assert report["rotated"] == [str(old[0]), str(old[1])]
    assert {p.name for p in old[0].parent.iterdir()} == {
        old[2].name, Path(report["path"]).name, "explicit.zip", *(p.name for p in named),
    }


def test_restore_does_not_rotate_out_its_own_source(config: MemoryOSConfig) -> None:
    backup = MemoryBackup(config)
    source = Path(backup.create()["path"])
    source = source.rename(source.with_name("memory-20200101T000000000000Z.zip"))
    config.data["backup_keep"] = 1
    report = backup.restore(source)
    assert source.exists() and Path(report["previous_state"]).exists()
    assert report["rotated"] == []


def test_backup_keep_zero_keeps_all_and_a_bad_value_deletes_nothing(config: MemoryOSConfig) -> None:
    old = _old_backups(config, 3)
    config.data["backup_keep"] = 0
    assert MemoryBackup(config).create()["rotated"] == []
    before = set(old[0].parent.iterdir())
    for bad in (-1, "2", True, None):
        config.data["backup_keep"] = bad
        with pytest.raises(ConfigInvalidError, match="backup_keep"):
            MemoryBackup(config).create()
    assert set(old[0].parent.iterdir()) == before


def test_undeletable_old_backup_does_not_fail_the_new_one(config: MemoryOSConfig, monkeypatch) -> None:
    config.data["backup_keep"] = 1
    old = _old_backups(config, 1)[0]
    real_unlink = Path.unlink

    def unlink(self, *args, **kwargs):
        if self == old:
            raise PermissionError("in use")
        real_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", unlink)
    report = MemoryBackup(config).create()
    assert report["rotated"] == [] and Path(report["path"]).exists() and old.exists()

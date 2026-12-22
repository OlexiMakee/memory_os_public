"""Backup and restore of one project's memory: JSONL graph files, task capsules and the SQLite database."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sqlite3
import tempfile
import zipfile
from contextlib import closing
from datetime import datetime, UTC
from pathlib import Path
from typing import Any

from memory_os.core.config import MemoryOSConfig
from memory_os.core.core import MemoryOS, check_schema_version
from memory_os.core.exceptions import StorageError
from memory_os.core.logger import get_logger
from memory_os.core.storage import FileSystemMemoryStorage

logger = get_logger(__name__)

FORMAT_VERSION = 1
MANIFEST = "manifest.json"
_CHUNK = 1024 * 1024
# Exactly the names create() generates: rotation must never touch a file the user named or put here.
_AUTO_NAME = re.compile(r"memory-\d{8}T\d{12}Z\.zip")


class BackupError(StorageError):
    """Raised when a backup cannot be written, verified or restored."""


def _sha256(path: Path) -> str:
    with open(path, "rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


class MemoryBackup:
    def __init__(self, config: MemoryOSConfig):
        self.config = config
        self.storage = FileSystemMemoryStorage()

    @property
    def backup_dir(self) -> Path:
        return self.config.memory_dir / "backups"

    def _name(self, path: Path) -> str:
        return path.relative_to(self.config.root_dir.resolve()).as_posix()

    def _data_files(self) -> dict[str, Path]:
        """Archive name -> file. Other spaces live in subdirectories of memory_dir and are not included."""
        memory_dir = self.config.memory_dir
        candidates = [self.config.capsules_file]
        for pattern in ("*.jsonl", "*.json", "archive/**/*"):
            candidates.extend(memory_dir.glob(pattern))
        return {
            self._name(path.resolve()): path
            for path in sorted(candidates)
            if path.is_file() and not path.name.startswith(".")
        }

    def _rotate(self, keep: int, protected: Path | None) -> list[str]:
        if keep == 0:
            return []
        # The name starts with the UTC time, so name order is age order.
        automatic = sorted(p for p in self.backup_dir.iterdir() if p.is_file() and _AUTO_NAME.fullmatch(p.name))
        rotated = []
        for path in automatic[:-keep]:
            if protected is not None and path.samefile(protected):
                continue
            try:
                path.unlink()
            except OSError as exc:
                # The new backup is already written; an undeletable old one must not turn that into a failure.
                logger.warning(f"old backup not removed: {exc}")
                continue
            rotated.append(str(path))
        return rotated

    def create(self, output: Path | None = None, protected: Path | None = None) -> dict[str, Any]:
        """Write a backup. One with an automatic name rotates out the oldest such backups, except `protected`."""
        created_at = datetime.now(UTC)
        keep = self.config.backup_keep
        automatic = output is None
        if output is None:
            output = self.backup_dir / f"memory-{created_at:%Y%m%dT%H%M%S%fZ}.zip"
        if output.exists():
            raise BackupError(f"{output} already exists")
        output.parent.mkdir(parents=True, exist_ok=True)

        partial = output.with_name(f".{output.name}.{os.getpid()}.tmp")
        try:
            with tempfile.TemporaryDirectory() as tmp, zipfile.ZipFile(partial, "w", zipfile.ZIP_DEFLATED) as archive:
                staged = Path(tmp) / "file"
                entries = {}
                for name, path in self._data_files().items():
                    # Copy under the lock, compress after it, so writers wait only for the copy.
                    with self.storage.locked(path, "sh"):
                        shutil.copyfile(path, staged)
                    entries[name] = _sha256(staged)
                    archive.write(staged, name)
                database = None
                if self.config.db_path.exists():
                    database = self._name(self.config.db_path)
                    snapshot = Path(tmp) / "db"
                    with closing(sqlite3.connect(self.config.db_path)) as source, \
                            closing(sqlite3.connect(snapshot)) as target:
                        check_schema_version(source, self.config.db_path)
                        source.backup(target)
                    entries[database] = _sha256(snapshot)
                    archive.write(snapshot, database)
                if not entries:
                    raise BackupError(f"nothing to back up in {self.config.memory_dir}")
                manifest = {
                    "format": FORMAT_VERSION,
                    "created_at": created_at.isoformat(timespec="seconds"),
                    "space": self.config.space,
                    "database": database,
                    "files": entries,
                }
                archive.writestr(MANIFEST, json.dumps(manifest, indent=2))
            os.replace(partial, output)
        finally:
            partial.unlink(missing_ok=True)
        rotated = self._rotate(keep, protected) if automatic else []
        return {"path": str(output), "rotated": rotated, **manifest}

    def verify(self, path: Path) -> dict[str, Any]:
        """Check the archive against its manifest and this project. Returns the manifest."""
        with tempfile.TemporaryDirectory() as tmp:
            return self._unpack(path, Path(tmp))

    def _unpack(self, path: Path, target: Path) -> dict[str, Any]:
        """Extract to `target/<index>` in manifest order: archive names are never used as paths."""
        try:
            with zipfile.ZipFile(path) as archive:
                manifest = json.loads(archive.read(MANIFEST))
                if manifest["format"] != FORMAT_VERSION:
                    raise BackupError(f"{path}: unsupported backup format {manifest['format']}")
                if manifest["space"] != self.config.space:
                    raise BackupError(f"{path}: backup of space '{manifest['space']}', not '{self.config.space}'")
                for index, (name, digest) in enumerate(manifest["files"].items()):
                    self._require_known_location(path, name, manifest["database"])
                    extracted = target / str(index)
                    with archive.open(name) as source, open(extracted, "wb") as handle:
                        shutil.copyfileobj(source, handle, _CHUNK)
                    if _sha256(extracted) != digest:
                        raise BackupError(f"{path}: checksum mismatch for {name}")
                    if name == manifest["database"]:
                        with closing(sqlite3.connect(extracted)) as conn:
                            check_schema_version(conn, f"{path}: {name}")
        except (OSError, zipfile.BadZipFile, KeyError, TypeError, AttributeError, ValueError, sqlite3.DatabaseError) as exc:
            raise BackupError(f"{path}: not a readable memory_os backup: {exc}") from exc
        return manifest

    def _require_known_location(self, path: Path, name: str, database: str | None) -> None:
        if name == database:
            allowed = name == self._name(self.config.db_path)
        else:
            root = self.config.root_dir.resolve()
            resolved = (root / name).resolve()
            memory_dir = self.config.memory_dir.resolve()
            allowed = resolved == self.config.capsules_file.resolve() or (
                resolved.suffix in {".json", ".jsonl"} and resolved.parent == memory_dir
            ) or resolved.is_relative_to(memory_dir / "archive")
        if not allowed:
            raise BackupError(f"{path}: {name} does not belong to this project's memory")

    def restore(self, path: Path, dry_run: bool = False) -> dict[str, Any]:
        """Make the memory equal to the backup. The current state is backed up first."""
        with tempfile.TemporaryDirectory() as tmp:
            manifest = self._unpack(path, Path(tmp))
            current = self._data_files()
            removed = sorted(current.keys() - manifest["files"].keys())
            report = {"restored": list(manifest["files"]), "removed": removed, "previous_state": None, "rotated": []}
            if dry_run:
                return report
            if current or self.config.db_path.exists():
                previous = self.create(protected=path)
                report["previous_state"] = previous["path"]
                report["rotated"] = previous["rotated"]
            root = self.config.root_dir.resolve()
            for index, name in enumerate(manifest["files"]):
                extracted = Path(tmp) / str(index)
                if name == manifest["database"]:
                    self._restore_database(extracted)
                    continue
                destination = root / name
                with self.storage.locked(destination, "ex"):
                    # Same directory as the destination: os.replace cannot cross file systems.
                    partial = destination.with_name(f".{destination.name}.{os.getpid()}.tmp")
                    shutil.copyfile(extracted, partial)
                    os.replace(partial, destination)
            for name in removed:
                with self.storage.locked(current[name], "ex"):
                    current[name].unlink()
        return report

    def _restore_database(self, extracted: Path) -> None:
        # Copied through SQLite, not over the file: other processes may hold it open.
        self.config.db_path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(extracted)) as source, closing(sqlite3.connect(self.config.db_path)) as target:
            source.backup(target)
        MemoryOS(self.config)  # migrates a database from an older schema version

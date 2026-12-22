"""
DiskGuard — measures disk and SQLite file health for Memory OS.

Read-only except for one small bounded state file (data/disk_guard_state.json)
used to estimate write-rate between snapshots. Knows nothing about LLM
providers, compaction, or UI — see DEV_STRATEGY.md Stage 1.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import time
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from memory_os.core.config import MemoryOSConfig

DEFAULT_RESOURCES_CONFIG: dict[str, float] = {
    "min_free_disk_mb": 2048,
    "max_sqlite_db_mb": 256,
    "max_sqlite_wal_mb": 64,
    "max_jsonl_total_mb": 128,
    "max_observed_growth_mb_per_hour": 128,
}

_PATCH_TAIL_ID = re.compile(r'"id": "([^"\\]*)", "status": "[^"\\]*"\}\s*$')


def _patch_line_id(line: str) -> str:
    # RelationPatch rows end with id/status (dataclass field order), so the
    # tail regex avoids json-decoding multi-MB legacy snapshot lines.
    match = _PATCH_TAIL_ID.search(line)
    if match:
        return match.group(1).strip()
    if not line.strip():
        return ""
    try:
        return str(json.loads(line).get("id", "")).strip()
    except (json.JSONDecodeError, AttributeError):
        return ""


def _is_full_snapshot(rollback: dict[str, Any]) -> bool:
    return any(key in rollback for key in ("nodes", "edges", "events"))


class _CompactSinks:
    def __init__(self, dry_run: bool, kept: Path, archive: Path, rollback: Path):
        self._dry_run = dry_run
        self._paths = {"kept": kept, "archive": archive, "rollback": rollback}
        self._handles: dict[str, Any] = {}

    def write(self, name: str, record: dict[str, Any]) -> None:
        self.write_line(name, json.dumps(record, ensure_ascii=False))

    def write_line(self, name: str, line: str) -> None:
        if self._dry_run:
            return
        handle = self._handles.get(name)
        if handle is None:
            handle = open(self._paths[name], "w", encoding="utf-8")
            self._handles[name] = handle
        handle.write(line + "\n")

    def close(self) -> None:
        for handle in self._handles.values():
            handle.close()

    def discard(self) -> None:
        for name in self._handles:
            self._paths[name].unlink(missing_ok=True)


DEFAULT_MEMORY_CONFIG: dict[str, float] = {
    "events_soft_limit_mb": 16,
    "patches_soft_limit_mb": 256,
}


@dataclass
class SQLiteFileHealth:
    db_path: str
    db_mb: float
    wal_mb: float
    shm_mb: float
    exceeds_max_db: bool
    exceeds_max_wal: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "db_path": self.db_path,
            "db_mb": self.db_mb,
            "wal_mb": self.wal_mb,
            "shm_mb": self.shm_mb,
            "exceeds_max_db": self.exceeds_max_db,
            "exceeds_max_wal": self.exceeds_max_wal,
        }


@dataclass
class DiskSnapshot:
    timestamp: float
    free_disk_mb: float
    jsonl_total_mb: float
    events_jsonl_mb: float
    events_soft_limit_mb: float
    patches_jsonl_mb: float
    patches_soft_limit_mb: float
    sqlite: SQLiteFileHealth
    growth_mb_per_hour: float | None
    low_disk: bool
    exceeds_max_jsonl: bool
    events_soft_limit_exceeded: bool
    patches_soft_limit_exceeded: bool
    growth_alert: bool

    @property
    def level(self) -> str:
        """'cool' | 'hot' — any configured threshold breached means 'hot'."""
        if (
            self.low_disk
            or self.sqlite.exceeds_max_db
            or self.sqlite.exceeds_max_wal
            or self.exceeds_max_jsonl
            or self.events_soft_limit_exceeded
            or self.patches_soft_limit_exceeded
            or self.growth_alert
        ):
            return "hot"
        return "cool"

    def to_dict(self) -> dict[str, Any]:
        return {
            "timestamp": self.timestamp,
            "free_disk_mb": self.free_disk_mb,
            "jsonl_total_mb": self.jsonl_total_mb,
            "events_jsonl_mb": self.events_jsonl_mb,
            "events_soft_limit_mb": self.events_soft_limit_mb,
            "patches_jsonl_mb": self.patches_jsonl_mb,
            "patches_soft_limit_mb": self.patches_soft_limit_mb,
            "sqlite": self.sqlite.to_dict(),
            "growth_mb_per_hour": self.growth_mb_per_hour,
            "low_disk": self.low_disk,
            "exceeds_max_jsonl": self.exceeds_max_jsonl,
            "events_soft_limit_exceeded": self.events_soft_limit_exceeded,
            "patches_soft_limit_exceeded": self.patches_soft_limit_exceeded,
            "growth_alert": self.growth_alert,
            "level": self.level,
        }


class DiskGuard:
    """Snapshots free disk space, SQLite DB/WAL size, and JSONL size against configured budgets."""

    def __init__(self, config: MemoryOSConfig):
        self.config = config
        self.settings: dict[str, float] = {
            **DEFAULT_RESOURCES_CONFIG,
            **config.data.get("resources", {}),
        }
        self.memory_settings: dict[str, float] = {
            **DEFAULT_MEMORY_CONFIG,
            **config.data.get("memory", {}),
        }
        self.state_file = config.root_dir / "data" / "disk_guard_state.json"

    @staticmethod
    def _mb(path: Path) -> float:
        if not path.exists():
            return 0.0
        return round(path.stat().st_size / (1024 * 1024), 3)

    def _sqlite_health(self) -> SQLiteFileHealth:
        db_path = self.config.db_path
        db_mb = self._mb(db_path)
        wal_mb = self._mb(Path(str(db_path) + "-wal"))
        shm_mb = self._mb(Path(str(db_path) + "-shm"))
        return SQLiteFileHealth(
            db_path=str(db_path),
            db_mb=db_mb,
            wal_mb=wal_mb,
            shm_mb=shm_mb,
            exceeds_max_db=db_mb > self.settings["max_sqlite_db_mb"],
            exceeds_max_wal=wal_mb > self.settings["max_sqlite_wal_mb"],
        )

    def _jsonl_total_mb(self) -> float:
        memory_dir = self.config.memory_dir
        if not memory_dir.exists():
            return 0.0
        total = 0.0
        for p in memory_dir.glob("*.jsonl"):
            try:
                total += p.stat().st_size
            except FileNotFoundError:
                pass
        return round(total / (1024 * 1024), 3)

    def _events_jsonl_mb(self) -> float:
        return self._mb(self.config.memory_dir / "events.jsonl")

    def _patches_jsonl_mb(self) -> float:
        return self._mb(self.config.memory_dir / "patches.jsonl")

    def _free_disk_mb(self) -> float:
        try:
            usage = shutil.disk_usage(self.config.root_dir)
            return round(usage.free / (1024 * 1024), 1)
        except (FileNotFoundError, OSError):
            return 0.0

    def _load_previous(self) -> dict[str, Any] | None:
        if not self.state_file.exists():
            return None
        try:
            return json.loads(self.state_file.read_text(encoding="utf-8"))
        except Exception:
            return None

    def _save_state(self, timestamp: float, tracked_mb: float, growth_mb_per_hour: float | None = None) -> None:
        try:
            self.state_file.parent.mkdir(parents=True, exist_ok=True)
            self.state_file.write_text(
                json.dumps({
                    "timestamp": timestamp,
                    "tracked_mb": tracked_mb,
                    "growth_mb_per_hour": growth_mb_per_hour
                }),
                encoding="utf-8",
            )
        except OSError as exc:
            print(f"Warning: cannot save disk guard state {self.state_file}: {exc}", file=sys.stderr)

    def snapshot(self) -> DiskSnapshot:
        now = time.time()
        sqlite = self._sqlite_health()
        jsonl_mb = self._jsonl_total_mb()
        events_jsonl_mb = self._events_jsonl_mb()
        patches_jsonl_mb = self._patches_jsonl_mb()
        tracked_mb = sqlite.db_mb + sqlite.wal_mb + jsonl_mb

        growth_mb_per_hour = None
        previous = self._load_previous()
        if previous:
            elapsed_seconds = now - previous["timestamp"]
            if elapsed_seconds < 60:
                growth_mb_per_hour = previous.get("growth_mb_per_hour")
            else:
                elapsed_hours = elapsed_seconds / 3600
                if elapsed_hours > 0:
                    growth_mb_per_hour = round((tracked_mb - previous["tracked_mb"]) / elapsed_hours, 3)

        free_disk_mb = self._free_disk_mb()
        low_disk = free_disk_mb < self.settings["min_free_disk_mb"]
        exceeds_max_jsonl = jsonl_mb > self.settings["max_jsonl_total_mb"]
        events_soft_limit_mb = self.memory_settings["events_soft_limit_mb"]
        patches_soft_limit_mb = self.memory_settings["patches_soft_limit_mb"]
        events_soft_limit_exceeded = events_jsonl_mb > events_soft_limit_mb
        patches_soft_limit_exceeded = patches_jsonl_mb > patches_soft_limit_mb
        growth_alert = bool(
            growth_mb_per_hour is not None
            and growth_mb_per_hour > self.settings["max_observed_growth_mb_per_hour"]
        )

        result = DiskSnapshot(
            timestamp=now,
            free_disk_mb=free_disk_mb,
            jsonl_total_mb=jsonl_mb,
            events_jsonl_mb=events_jsonl_mb,
            events_soft_limit_mb=events_soft_limit_mb,
            patches_jsonl_mb=patches_jsonl_mb,
            patches_soft_limit_mb=patches_soft_limit_mb,
            sqlite=sqlite,
            growth_mb_per_hour=growth_mb_per_hour,
            low_disk=low_disk,
            exceeds_max_jsonl=exceeds_max_jsonl,
            events_soft_limit_exceeded=events_soft_limit_exceeded,
            patches_soft_limit_exceeded=patches_soft_limit_exceeded,
            growth_alert=growth_alert,
        )
        self._save_state(now, tracked_mb, growth_mb_per_hour)
        return result

    def compact_patches(self, dry_run: bool = False) -> dict[str, Any]:
        """Archive superseded patch rows and externalize full-graph rollback snapshots.

        Streams the log twice with bounded memory, so multi-GB histories can be
        compacted; per-key diff snapshots are small and stay inline.
        """
        from memory_os.core.storage import FileSystemMemoryStorage

        patches_path = self.config.memory_dir / "patches.jsonl"
        if not patches_path.exists():
            return {"ok": True, "dry_run": dry_run, "action": "patch_archive", "detail": "patches.jsonl missing"}

        with FileSystemMemoryStorage().locked(patches_path, "ex"):
            latest_line_by_id: dict[str, int] = {}
            with open(patches_path, encoding="utf-8") as handle:
                for idx, line in enumerate(handle):
                    patch_id = _patch_line_id(line)
                    if patch_id:
                        latest_line_by_id[patch_id] = idx
            keep_lines = set(latest_line_by_id.values())

            archive_dir = self.config.memory_dir / "archive"
            stamp = int(time.time())
            archive_path = archive_dir / f"patches-{stamp}.jsonl"
            rollback_archive_path = archive_dir / f"patch-rollbacks-{stamp}.jsonl"
            rollback_relpath = rollback_archive_path.relative_to(self.config.root_dir).as_posix()
            tmp_path = patches_path.with_name(patches_path.name + ".compact.tmp")

            counts = {"before": 0, "kept": 0, "archived": 0, "rollback": 0, "unparsable": 0}
            if not dry_run:
                archive_dir.mkdir(parents=True, exist_ok=True)
            sinks = _CompactSinks(dry_run, tmp_path, archive_path, rollback_archive_path)
            try:
                with open(patches_path, encoding="utf-8") as handle:
                    for idx, line in enumerate(handle):
                        if not line.strip():
                            continue
                        try:
                            record = json.loads(line)
                        except json.JSONDecodeError:
                            sinks.write_line("kept", line.rstrip("\n"))
                            counts["unparsable"] += 1
                            continue
                        counts["before"] += 1
                        patch_id = str(record.get("id", "")).strip()
                        if patch_id and idx not in keep_lines:
                            counts["archived"] += 1
                            sinks.write("archive", record)
                            continue
                        counts["kept"] += 1
                        payload = record.get("payload")
                        rollback = payload.get("_rollback") if isinstance(payload, dict) else None
                        if isinstance(rollback, dict) and _is_full_snapshot(rollback):
                            counts["rollback"] += 1
                            sinks.write("rollback", {"patch_id": patch_id, "rollback": rollback})
                            payload = {k: v for k, v in payload.items() if k != "_rollback"}
                            payload["_rollback_archived"] = True
                            payload["_rollback_archive"] = rollback_relpath
                            record["payload"] = payload
                        sinks.write("kept", record)
            finally:
                sinks.close()

            result = {
                "ok": True,
                "dry_run": dry_run,
                "action": "patch_archive",
                "before_records": counts["before"],
                "kept_records": counts["kept"],
                "archived_records": counts["archived"],
                "rollback_archived_records": counts["rollback"],
                "unparsable_lines_kept": counts["unparsable"],
            }
            if dry_run or (not counts["archived"] and not counts["rollback"]):
                sinks.discard()
                return result
            if counts["archived"]:
                result["archive_path"] = str(archive_path)
            if counts["rollback"]:
                result["rollback_archive_path"] = str(rollback_archive_path)
            os.replace(tmp_path, patches_path)
            return result

    def compact(self, dry_run: bool = False) -> dict[str, Any]:
        """Run bounded local resource compaction actions."""
        patch_archive = self.compact_patches(dry_run=dry_run)
        return {
            "ok": bool(patch_archive.get("ok")),
            "dry_run": dry_run,
            "patch_archive": patch_archive,
            "snapshot": self.snapshot().to_dict(),
        }

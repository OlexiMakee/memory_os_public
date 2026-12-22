import errno
import json
import os
import hashlib
from pathlib import Path
from typing import IO, Any
from collections.abc import Iterator
from contextlib import contextmanager
from memory_os.core.interfaces import IMemoryStorage
from memory_os.core.logger import get_logger

logger = get_logger(__name__)

_READ_ONLY_ERRNOS = (errno.EACCES, errno.EPERM, errno.EROFS)

class FileSystemMemoryStorage(IMemoryStorage):
    """Concrete implementation of IMemoryStorage using the local filesystem with flock concurrency control."""

    @contextmanager
    def locked(self, filepath: Path, mode: str) -> Iterator[None]:
        """Acquire an advisory flock for the file.
        
        mode: 'sh' for shared (LOCK_SH, for reads), 'ex' for exclusive (LOCK_EX, for writes)
        """
        if mode == "sh" and not filepath.exists():
            yield
            return

        from memory_os.core.file_lock import locked_file
        lock_path = filepath.parent / f".{filepath.name}.lock"
        if mode == "sh":
            handle = self._open_reader_lock(lock_path)
            if handle is None:
                yield
                return
        else:
            filepath.parent.mkdir(parents=True, exist_ok=True)
            handle = open(lock_path, "a+", encoding="utf-8")
        with handle, locked_file(handle, exclusive=mode != "sh"):
            yield

    @staticmethod
    def _open_reader_lock(lock_path: Path) -> IO[str] | None:
        """Lock file for a shared lock, or None where this process may not create one."""
        try:
            return open(lock_path, "a+", encoding="utf-8")
        except OSError as exc:
            if exc.errno not in _READ_ONLY_ERRNOS:
                raise
        # Another user's writer may still hold this lock; a read-only handle is enough to wait for it.
        try:
            return open(lock_path, encoding="utf-8")
        except (FileNotFoundError, PermissionError):
            # Reading without a lock is safe enough: rewrites are atomic renames and a half-appended row is skipped.
            return None

    def load_jsonl(self, filepath: Path) -> list[dict[str, Any]]:
        with self.locked(filepath, "sh"):
            if not filepath.exists():
                return []
            items = []
            with open(filepath, encoding="utf-8") as f:
                for line in f:
                    if line.strip():
                        try:
                            items.append(json.loads(line))
                        except json.JSONDecodeError:
                            continue
            return items

    def iter_jsonl(self, filepath: Path, contains: str = "") -> Iterator[dict[str, Any]]:
        """Stream rows; `contains` skips json.loads for lines that cannot match (raw substring)."""
        with self.locked(filepath, "sh"):
            if not filepath.exists():
                return
            with open(filepath, encoding="utf-8") as f:
                for line in f:
                    if contains and contains not in line:
                        continue
                    if not line.strip():
                        continue
                    try:
                        yield json.loads(line)
                    except json.JSONDecodeError:
                        continue

    @staticmethod
    def _unparsable_lines(filepath: Path) -> list[str]:
        if not filepath.exists():
            return []
        bad = []
        with open(filepath, encoding="utf-8") as f:
            for line in f:
                if not line.strip():
                    continue
                try:
                    json.loads(line)
                except json.JSONDecodeError:
                    bad.append(line.rstrip("\n"))
        return bad

    @staticmethod
    def _lacks_trailing_newline(filepath: Path) -> bool:
        if not filepath.exists() or filepath.stat().st_size == 0:
            return False
        with open(filepath, "rb") as f:
            f.seek(-1, os.SEEK_END)
            return f.read(1) != b"\n"

    def save_jsonl(self, filepath: Path, items: list[dict[str, Any]]) -> None:
        with self.locked(filepath, "ex"):
            filepath.parent.mkdir(parents=True, exist_ok=True)
            unparsable = self._unparsable_lines(filepath)
            if unparsable:
                logger.warning(
                    f"{filepath}: kept {len(unparsable)} unparsable line(s) at end of file; "
                    "run 'memory_os validate' and repair them"
                )
            # Temp file + rename so a killed writer never leaves a truncated canonical file.
            tmp_path = filepath.with_name(f".{filepath.name}.{os.getpid()}.tmp")
            with open(tmp_path, "w", encoding="utf-8") as f:
                for item in items:
                    f.write(json.dumps(item) + "\n")
                # Readers skip these lines, so callers rewrite the file without knowing they exist.
                # Kept in place, they stay recoverable and `validate` keeps reporting them.
                f.writelines(line + "\n" for line in unparsable)
            os.replace(tmp_path, filepath)

    def append_jsonl(self, filepath: Path, item: dict[str, Any]) -> None:
        with self.locked(filepath, "ex"):
            filepath.parent.mkdir(parents=True, exist_ok=True)
            # A writer killed mid-append leaves no trailing newline; without one the new row would merge into it.
            separator = "\n" if self._lacks_trailing_newline(filepath) else ""
            with open(filepath, "a", encoding="utf-8") as f:
                f.write(separator + json.dumps(item) + "\n")

    def load_json(self, filepath: Path) -> dict[str, Any]:
        with self.locked(filepath, "sh"):
            if not filepath.exists():
                return {}
            try:
                if filepath.stat().st_size == 0:
                    return {}
            except Exception as _e:
                import sys as _sys
                print(f"Ignored exception: {_e}", file=_sys.stderr)

            with open(filepath, encoding="utf-8") as f:
                content = f.read()
            if not content.strip():
                return {}

            try:
                return json.loads(content)
            except Exception as e:
                import logging
                logger = logging.getLogger("memory_os.storage")
                logger.warning(f"CRITICAL: JSON file at {filepath} exists but could not be parsed: {e}")
                raise e

    def save_json(self, filepath: Path, item: dict[str, Any]) -> None:
        with self.locked(filepath, "ex"):
            filepath.parent.mkdir(parents=True, exist_ok=True)
            tmp_path = filepath.with_name(f".{filepath.name}.{os.getpid()}.tmp")
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(item, f, indent=2)
            os.replace(tmp_path, filepath)

    def read_lines(self, filepath: Path) -> list[str]:
        with self.locked(filepath, "sh"):
            if not filepath.exists():
                return []
            with open(filepath, encoding="utf-8") as f:
                return f.readlines()

    def exists(self, filepath: Path) -> bool:
        return filepath.exists()

    def get_sha256(self, filepath: Path) -> str:
        with self.locked(filepath, "sh"):
            if not filepath.exists():
                return ""
            h = hashlib.sha256()
            with open(filepath, "rb") as f:
                while chunk := f.read(8192):
                    h.update(chunk)
            return h.hexdigest()

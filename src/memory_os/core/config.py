import hashlib
import json
import os
from functools import cache
from pathlib import Path
from typing import Any

from memory_os.core.exceptions import ConfigInvalidError
from memory_os.core.interfaces import IMemoryOSConfig
from memory_os.core.logger import get_logger
from memory_os.core.safe_id import confine_to_root, validate_safe_id
from memory_os.core.agents import KNOWN_AGENTS
from datetime import UTC

logger = get_logger(__name__)

class MemoryOSConfig(IMemoryOSConfig):
    """Manages the configuration and paths for Memory OS."""

    def __init__(self, config_path: str | None = None, space: str = "default"):
        self.space = validate_safe_id(space, "space")
        # 1. Resolve config file path: parameter -> env var -> default project root
        if config_path:
            self.config_path = Path(config_path).resolve()
        else:
            env_path = os.environ.get("MEMORY_OS_CONFIG_PATH")
            if env_path:
                self.config_path = Path(env_path).resolve()
            else:
                # Default to current working directory
                self.config_path = Path.cwd() / "memory_os.config.json"

        self.root_dir = self.config_path.parent
        self.data = self._load_config()

    def _load_config(self) -> dict[str, Any]:
        if not self.config_path.exists():
            # Fall back to default developer profile values if no config found
            return {
                "version": "0.1",
                "profile": "developer",
                "memory_dir": "memory",
                "capsules_file": "agent_context/task_capsules.jsonl",
                "snapshot_file": "agent_context/memory_snapshot.json",
                "workflows": ["product", "memory_os"],
                "step_scale": "1..12",
                "resource_mode": "normal",
                "db_path": "memory/memory_os.db",
                "budget": {
                    "max_daily_tokens": 50000
                }
            }
        # Defaults here would silently point memory_dir, db_path and policies somewhere else.
        try:
            data = json.loads(self.config_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ConfigInvalidError(f"cannot read config {self.config_path}: {exc}") from exc
        if not isinstance(data, dict):
            raise ConfigInvalidError(f"config {self.config_path} must be a JSON object")
        return data

    @property
    def profile(self) -> str:
        return self.data.get("profile", "developer")

    @property
    def language_policy(self) -> str:
        return str(self.data.get("language_policy", "en-telegraphic") or "en-telegraphic").strip().lower()

    @property
    def memory_dir(self) -> Path:
        val = self.data.get("memory_dir", "memory")
        base = confine_to_root(val, self.root_dir)
        if self.space == "default":
            return base
        return (base / self.space).resolve()

    @property
    def internal_memory_dir(self) -> Path:
        env_dir = os.environ.get("MEMORY_OS_INTERNAL_MEMORY_DIR")
        if env_dir:
            return Path(env_dir).resolve()
        return (Path(__file__).resolve().parent.parent / "memory_graph").resolve()

    @property
    def persona_memory_dir(self) -> Path:
        return (self.root_dir / "memory_os" / "user_persona").resolve()

    @property
    def capsules_file(self) -> Path:
        if self.space == "default":
            val = self.data.get("capsules_file", "agent_context/task_capsules.jsonl")
            return confine_to_root(val, self.root_dir)
        return self.memory_dir / "task_capsules.jsonl"

    @property
    def snapshot_file(self) -> Path:
        if self.space == "default":
            val = self.data.get("snapshot_file", "agent_context/memory_snapshot.json")
            return confine_to_root(val, self.root_dir)
        return self.memory_dir / "memory_snapshot.json"

    @property
    def proposals_file(self) -> Path:
        val = self.data.get("proposals_file", "agent_proposals/admin_proposals.jsonl")
        return confine_to_root(val, self.root_dir)

    @property
    def workflows(self) -> list[str]:
        return self.data.get("workflows", ["product", "memory_os"])

    @property
    def step_scale(self) -> str:
        return self.data.get("step_scale", "1..12")

    @property
    def resource_mode(self) -> str:
        return self.data.get("resource_mode", "normal")

    @property
    def db_path(self) -> Path:
        if self.space == "default":
            val = self.data.get("db_path", "memory/memory_os.db")
            return confine_to_root(val, self.root_dir)
        return self.memory_dir / "memory_os.db"

    @property
    def backup_keep(self) -> int:
        """How many automatically named backups to keep; 0 keeps all."""
        value = self.data.get("backup_keep", 10)
        # A typo here must not delete backups.
        if type(value) is not int or value < 0:
            raise ConfigInvalidError(f"backup_keep in {self.config_path} must be a whole number, 0 or more: {value!r}")
        return value

    @property
    def ui_port(self) -> int:
        return self.data.get("ui_port", 8080)

    @property
    def default_agent(self) -> str:
        return self.data.get("default_agent", "codex")

    @property
    def daemon_port(self) -> int:
        return self.data.get("daemon_port", 22467)

    @property
    def confidence_threshold(self) -> float:
        memory_cfg = self.data.get("memory", {})
        if isinstance(memory_cfg, dict) and "confidence_threshold" in memory_cfg:
            return float(memory_cfg["confidence_threshold"])
        return float(self.data.get("confidence_threshold", 0.7))

    @property
    def semantic_similarity_threshold(self) -> float:
        memory_cfg = self.data.get("memory", {})
        if isinstance(memory_cfg, dict):
            return float(memory_cfg.get("semantic_similarity_threshold", 0.60))
        return 0.60

    @property
    def semantic_fallback_threshold(self) -> float:
        memory_cfg = self.data.get("memory", {})
        if isinstance(memory_cfg, dict):
            return float(memory_cfg.get("semantic_fallback_threshold", 0.65))
        return 0.65

    @property
    def memory_roots(self) -> list[Path]:
        """Returns ordered list of memory roots for cascade resolution (Local > Configured > Global)."""
        roots: list[Path] = [self.root_dir]
        env_roots = os.environ.get("MEMORY_OS_ROOTS")
        if env_roots:
            for p in env_roots.split(os.pathsep):
                p_str = p.strip()
                if p_str:
                    p_path = Path(p_str).resolve()
                    if p_path.exists() and p_path not in roots:
                        roots.append(p_path)
        global_root = Path.home() / ".memory_os"
        if global_root.exists() and global_root not in roots:
            roots.append(global_root)
        return roots

    @property
    def workspace_id(self) -> str:
        return hashlib.sha256(str(self.root_dir).encode("utf-8")).hexdigest()[:12]

    @property
    def tmux_session_name(self) -> str:
        """Returns dynamic session name based on root directory name or hash."""
        slug = "".join(ch if ch.isalnum() else "_" for ch in self.root_dir.name.lower()).strip("_")
        if not slug or slug == "memory_os":
            return "memory_os_workspace"
        return f"memory_os_{slug}_{self.workspace_id[:8]}"

    @property
    def agent_panes(self) -> dict[str, int]:
        """Returns mapping of agent IDs to pane indices."""
        res = {agent: i for i, agent in enumerate(KNOWN_AGENTS)}
        res["telegram-chat"] = len(KNOWN_AGENTS)
        return res


@cache
def _warn_unknown_timezone(tz_name: str) -> None:
    logger.warning(
        f"time zone '{tz_name}' not found, using system time; "
        "Windows has no zone database: pip install tzdata"
    )


def user_timezone(config: Any | None = None):
    from datetime import datetime
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

    data = getattr(config, "data", {}) if config is not None else {}
    tz_name = (
        os.environ.get("MEMORY_OS_USER_TZ")
        or data.get("user_timezone")
        or data.get("timezone")
        or ""
    ).strip()
    if tz_name:
        if tz_name.upper() == "UTC":
            return UTC
        try:
            return ZoneInfo(tz_name)
        except ZoneInfoNotFoundError:
            _warn_unknown_timezone(tz_name)
    return datetime.now().astimezone().tzinfo or UTC


def now_local_iso(config: Any | None = None) -> str:
    from datetime import datetime

    return datetime.now(user_timezone(config)).replace(microsecond=0).isoformat(timespec="seconds")


def parse_timecode(value: Any, assume_tz=None):
    from datetime import datetime

    if assume_tz is None:
        assume_tz = UTC
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text or text.lower() == "fresh":
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=assume_tz)
    return parsed

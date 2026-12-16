"""Agent Health Probe for checking CLI, model, and script agent health and quotas."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any, Dict, Optional

from memory_os.toolkit.agent_registry import load_agent_registry

_HEALTH_CACHE_FILE = "agent_context/agents/health_cache.json"

_RATE_LIMIT_KEYWORDS = (
    "rate limit",
    "rate_limit",
    "quota exceeded",
    "usage limit",
    "too many requests",
    "429",
)


class AgentHealthProbe:
    """Probes registered agents for availability, binary presence, and rate limits."""

    def __init__(self, root: Path):
        self.root = root
        self.cache_path = self.root / _HEALTH_CACHE_FILE

    def _load_cache(self) -> Dict[str, Any]:
        if not self.cache_path.exists():
            return {}
        try:
            return json.loads(self.cache_path.read_text(encoding="utf-8"))
        except Exception:
            return {}

    def _save_cache(self, cache: Dict[str, Any]) -> None:
        try:
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            self.cache_path.write_text(json.dumps(cache, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        except Exception as _e:
            import sys as _sys
            print(f'Ignored exception: {_e}', file=_sys.stderr)

    def verify_system_prompt(self, agent_id: str, cfg: Dict[str, Any]) -> Dict[str, Any]:
        kind = cfg.get("kind", "")
        if kind in ("script", "shell"):
            return {"ok": True, "detail": "deterministic tool (no system prompt needed)"}

        prompt_text = cfg.get("system_prompt")
        if not prompt_text:
            prompt_file = cfg.get("system_prompt_file")
            if prompt_file:
                path = self.root / prompt_file
                if path.exists():
                    try:
                        prompt_text = path.read_text(encoding="utf-8")
                    except Exception as exc:
                        return {"ok": False, "detail": f"failed reading system_prompt_file: {exc}"}
                else:
                    return {"ok": False, "detail": f"system_prompt_file not found: {prompt_file}"}
            else:
                fallback = self.root / "agent_context" / "agents" / "prompts" / f"{agent_id}.md"
                if fallback.exists():
                    try:
                        prompt_text = fallback.read_text(encoding="utf-8")
                    except Exception as _e:
                        import sys as _sys
                        print(f'Ignored exception: {_e}', file=_sys.stderr)

        if not prompt_text:
            return {"ok": False, "detail": "no system prompt configured"}

        text_lower = prompt_text.lower()
        has_memory_os = "memory_os" in text_lower or "memory.search" in text_lower or "memory.write" in text_lower
        has_prioritization = any(kw in text_lower for kw in ["priorit", "mandatory", "first", "must", "tool"])
        if has_memory_os and has_prioritization:
            return {"ok": True, "detail": "system prompt prioritizes memory_os tools"}
        elif has_memory_os:
            return {"ok": True, "detail": "system prompt references memory_os"}
        else:
            return {"ok": False, "detail": "system prompt missing memory_os tool prioritization"}


    def check(self, agent_id: str, cfg: Optional[Dict[str, Any]] = None, ttl: int = 60, force: bool = False) -> Dict[str, Any]:
        now = time.time()
        cache = self._load_cache()

        if not force and agent_id in cache:
            entry = cache[agent_id]
            if isinstance(entry, dict) and (now - entry.get("ts", 0)) < ttl:
                return entry

        if cfg is None:
            registry = load_agent_registry(self.root)
            cfg = registry.get("agent", {}).get(agent_id)

        if not cfg:
            result = {"status": "missing_registry", "detail": f"Agent '{agent_id}' not in registry", "ts": now}
            cache[agent_id] = result
            self._save_cache(cache)
            return result

        kind = cfg.get("kind", "cli_agent")
        cmd = cfg.get("command", [])
        binary = cmd[0] if cmd else None

        if kind in ("shell", "script"):
            if binary and shutil.which(binary) is None:
                result = {"status": "missing_binary", "detail": f"Binary '{binary}' not found", "ts": now}
            else:
                result = {"status": "ok", "detail": "Available", "ts": now}

        elif kind == "local_model":
            if binary == "ollama" and shutil.which(binary) is None:
                from memory_os.core.llm_service import ollama_http_health
                health = ollama_http_health(timeout=1.5)
                if health.get("ok"):
                    result = {"status": "ok", "detail": f"ollama HTTP {health['host']} model={health['model']}", "ts": now}
                else:
                    result = {"status": "unreachable", "detail": "Ollama HTTP API unreachable", "ts": now}
            elif binary and shutil.which(binary) is None:
                result = {"status": "missing_binary", "detail": f"Binary '{binary}' not found", "ts": now}
            else:
                result = {"status": "ok", "detail": "Available", "ts": now}

        elif kind == "cli_agent":
            if not binary or shutil.which(binary) is None:
                result = {"status": "missing_binary", "detail": f"Binary '{binary}' not found in PATH", "ts": now}
            else:
                probe_cmd = [binary, "--version"]
                try:
                    proc = subprocess.run(probe_cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=2.5)
                    output = (proc.stdout + "\n" + proc.stderr).lower()
                    if any(kw in output for kw in _RATE_LIMIT_KEYWORDS):
                        result = {"status": "rate_limited", "detail": "Rate limit / quota error detected in probe output", "ts": now}
                    elif proc.returncode != 0 and proc.returncode != 1:
                        result = {"status": "error", "detail": f"Probe exited with code {proc.returncode}", "ts": now}
                    else:
                        result = {"status": "ok", "detail": "Binary executable and responsive", "ts": now}
                except subprocess.TimeoutExpired:
                    result = {"status": "timeout", "detail": "Probe command timed out", "ts": now}
                except Exception as exc:
                    result = {"status": "error", "detail": str(exc), "ts": now}

        else:
            result = {"status": "ok", "detail": f"Unknown kind '{kind}' assumed ok", "ts": now}

        result["prompt"] = self.verify_system_prompt(agent_id, cfg)
        cache[agent_id] = result
        self._save_cache(cache)
        return result



    def check_all(self, ttl: int = 60, force: bool = False) -> Dict[str, Dict[str, Any]]:
        registry = load_agent_registry(self.root)
        agents = registry.get("agent", {})
        results: Dict[str, Dict[str, Any]] = {}
        for agent_id, cfg in agents.items():
            results[agent_id] = self.check(agent_id, cfg, ttl=ttl, force=force)
        return results

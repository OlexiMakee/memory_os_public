# Memory OS - Root Index

Primary map for AI agents and human developers navigating this repository.

> **Ingestion order:** `INDEX.md` → `README.md` → `AGENTS.md` / `CLAUDE.md`.

---

## 📄 Root Documents

* [README.md](README.md) — Product overview, install, CLI surface, GitHub Action usage.
* [QUICKSTART.md](QUICKSTART.md) — Install from source, verify, first commands.
* [PRODUCT_BOUNDARY.md](PRODUCT_BOUNDARY.md) — What ships in the MIT core vs. out of scope.
* [AGENTS.md](AGENTS.md) / [CLAUDE.md](CLAUDE.md) — Operating rules for AI coding agents.
* [action.yml](action.yml) — GitHub Action: CI verification gate.
* [architecture.toml](architecture.toml) — Declared module layering.

`agent_context/` is created per project by `memory_os init`; it is not tracked here.

---

## 📚 Documentation

* [Architecture](src/memory_os/docs/ARCHITECTURE.md) — System boundaries and module connections.
* [Encyclopedia](src/memory_os/docs/ENCYCLOPEDIA.md) — Concepts and codebase navigation map (Ukrainian).
* [UI integration](src/memory_os/ui/integration.md) — Local Web Graph UI.

---

## ⚙️ Core Architecture Directories

* [src/memory_os/cli.py](src/memory_os/cli.py) — The single CLI entrypoint.
* [src/memory_os/core/](src/memory_os/core/) — Core repository, storage, and SQLite `MemoryOS` wrapper.
* [src/memory_os/modules/](src/memory_os/modules/) — Sub-components (e.g. compactor, searcher).
* [src/memory_os/toolkit/](src/memory_os/toolkit/) — Standalone tool pipelines (sync, validation, extraction).
* [src/memory_os/llm/](src/memory_os/llm/) — LLM prompt definitions and integration.
* [tests/](tests/) — Test suite (`PYTHONPATH=src pytest`).

---

*This file represents the ingestion entry point for any incoming AI agent.*

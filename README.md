# Memory OS

**Git-native Memory & Deterministic Verification Control Plane for AI Coding Agents (Claude Code, Cursor, Codex).**

Zero mandatory external dependencies. 100% local-first. Plain-file `JSONL` ground truth + `SQLite FTS5` search + merge-blocking CI/PR Evidence Gates.

---

## Why Memory OS?

| Pain Point (AI Coding Agents in 2026) | Cloud Vector Memory / Noisy AI Reviewers | **Memory OS** |
| :--- | :--- | :--- |
| **Black-box debugging** | Cannot see why the agent hallucinated | Plain-text `memory/*.jsonl` (100% git-diffable) + `memory log / revert` |
| **Token burn & latency** | LLM call on every memory write | Deterministic local writes + `SQLite FTS5` (0ms LLM latency) |
| **Memory pollution** | Stale logs & junk pile up | Lifecycle (`draft -> verified`), `triage`, `prune`, `security scan` |
| **Privacy / NDA / GDPR** | Uploads proprietary code to external SaaS | **100% Local-First** — CLI, MCP, and CI Gate run inside your own machine/runner |
| **AI PR "First-Pass Illusion"** | Rubber-stamped PRs with no proof tests ran | **Deterministic Evidence Gate** blocks merge unless commands actually passed |

---

## 60-Second Quickstart

```bash
# 1. Install (Python 3.11+, zero mandatory dependencies; not on PyPI yet)
pip install "git+https://github.com/OlexiMakee/memory_os_public.git@v0.2.5"

# 2. Initialize plain-file memory & spec structure in your repo
memory-os init

# 3. Connect stdio MCP to Claude Code, Cursor, or Codex in 1 command
memory-os mcp-install --client claude
memory-os mcp-install --client cursor
memory-os mcp-install --client codex
```

### Core Daily Workflow

```bash
# Search project memory & codebase symbols
memory-os search "authentication"

# Record an architectural fact or policy
memory-os memory write --type fact --summary "Use SQLite WAL mode for local index"
memory-os sync   # files -> SQLite; exits with 1 and lists rows that exist only in the database

# Enforce deterministic command evidence before marking a task done
memory-os evidence init --task feat-auth --risk-class medium
memory-os evidence add-command --task feat-auth -- pytest -q
memory-os evidence verify --task feat-auth

# Run local security & hygiene checks
memory-os security scan
memory-os doctor
```

---

## CI/PR Verification Gate (GitHub Action)

Block AI-generated pull requests that lack verified command evidence, leak secrets, or exceed blast-radius limits — **running 100% inside your GitHub Actions runner**:

```yaml
name: Memory OS Verification Gate
on: [pull_request]

jobs:
  verify:
    runs-on: ubuntu-latest
    permissions:
      contents: read
      pull-requests: write
      security-events: write
    steps:
      - uses: actions/checkout@v4
        with:
          fetch-depth: 0
      - uses: OlexiMakee/memory_os_public@v0.2.5
        with:
          require-evidence: "true"
          max-changed-files: "10"
          standards-base: ${{ github.event.pull_request.base.sha }}
          sarif-file: "memory-os-security.sarif"
```

All verification features — deterministic evidence gates, native **SARIF 2.1.0** export to GitHub Security, automated Markdown PR verification comments, local Web Graph UI, multi-agent `task` / `comm` / `handoff` coordination, and `stdio` MCP — are included out of the box with zero paywalls.

### Core CLI Overview

* **Memory & Graph:** `init`, `integrate`, `memory write|log|show|revert|health|curate|browse`, `sync`, `search`, `query`, `backlinks`, `link-infer`, `compact`, `compress`, `prune`, `transition`, `graph-map`, `snapshot`, `ui`
* **Verification & Security:** `validate`, `audit`, `doctor`, `spec`, `contract`, `context`, `evidence`, `review-pack`, `change-size`, `security scan`, `eval`, `release-check`
* **Multi-Agent Coordination:** `task`, `comm`, `feed`, `handoff`, `session start|verify|stamp` (verified resumable handoffs, [`docs/SESSION_CONTINUITY.md`](src/memory_os/docs/SESSION_CONTINUITY.md)), `plan`, `dispatch`, `git-commit-safe`, `exec-indexed`, `exec-search`
* **MCP & Skills:** `mcp`, `mcp-install`, `skills`, `export-skills`, `prompt`, `idea`, `route`, `budget`, `provider`, `adapters`
* **Engineering standards:** `standards list|show|install|status|check`

---

### Engineering Standards

Every project gets the same baseline: a 23-section AI engineering checklist including SOLID, UNIX principles, and macOS/Windows/Linux support. `init` adds the checklist copy (`agent_context/ENGINEERING_STANDARDS.md`) and one policy node with five decision nodes; `integrate` also adds a managed block to `AGENTS.md` (and to `CLAUDE.md` when it exists and does not import `AGENTS.md`).

Existing project, after upgrading the package:

```bash
memory_os standards install   # idempotent; keeps text outside the managed block
memory_os standards status    # exit 1 on drift
```

Project-specific rules go to `AGENTS.md`, outside the block, and win on conflict.

`standards check` enforces the machine-checkable items on **changed lines only**, so old code never blocks a commit. It runs in the pre-commit hook (`--staged`) and in the GitHub Action (`standards-base`). File-name rules cover every language; code rules cover Python.

```bash
memory_os standards check                  # working tree against HEAD
memory_os standards check --base origin/main
memory_os standards check --all            # full debt report
```

Exceptions need a reason: one line with `# standards: allow <rule>`, or the whole project in `memory_os.config.json`:

```json
{"standards": {"disabled_rules": {"stub-body": "protocol classes use empty bodies"}}}
```

### Scripting

Data goes to stdout, messages to stderr. Exit codes: `0` success, `1` failure or findings, `2` bad arguments or configuration, `130` Ctrl+C, `141` closed pipe. Agent-facing commands accept `--json`; some older ones use `--format json`.

### Backup and restore

```bash
memory_os backup create                 # prints the path of the new zip in memory/backups/
memory_os backup verify <file>          # checksums, schema version, space
memory_os backup restore <file> --dry-run
memory_os backup restore <file>         # backs up the current state first
```

A backup holds the JSONL graph, its archive, task capsules and the SQLite database of one space. Each file is copied consistently, but not all of them at one instant: stop agents that are writing first. The database records its schema version; an older one is migrated on open, a newer one is refused with exit code 2.

`memory/backups/` keeps the 10 newest automatically named backups; each new one deletes the oldest beyond that. Set `"backup_keep"` in `memory_os.config.json` to another number, or to `0` to keep all. Files written with `--output` or renamed are never deleted, so use that for a copy you want to keep.

### Read-only projects

`search`, `validate` and other reads work where nothing can be written, such as a read-only Docker mount or a system-wide install. Usage counters are skipped there, and without a SQLite index the search scans the JSONL graph.

## Supported Python

Every CPython release that is not end-of-life (currently 3.11-3.15). `pyproject.toml` is the only place versions are declared: CI builds its test matrix from the classifiers, runs the next CPython prerelease as a non-blocking job, and a weekly job fails when the floor reaches end-of-life or a new stable release is missing.

To move versions: edit `requires-python` and the `Programming Language :: Python :: 3.X` classifiers, then run `ruff check --fix src tests` (pyupgrade rules follow `requires-python`).

## License

Licensed under the **MIT License**. See [PRODUCT_BOUNDARY.md](PRODUCT_BOUNDARY.md) for product scope and architecture boundaries.

# Memory OS Quickstart

Short path from zero to a working install. Python 3.11+.

## 1. Install

From a tagged release (not on PyPI yet):

```bash
pip install "git+https://github.com/OlexiMakee/memory_os_public.git@v0.2.6"
```

From source, for development:

```bash
git clone https://github.com/OlexiMakee/memory_os_public.git
cd memory_os_public
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
```

## 2. Initialize

```bash
memory_os init
memory_os mcp-install --client claude   # or: cursor, codex
```

## 3. Verify

```bash
memory_os validate
memory_os resources snapshot
```

Expected result:

- `validate` passes.
- `resources snapshot` reports resource level `COOL` unless the host is out of disk.

For development installs, also run the test suite:

```bash
PYTHONPATH=src python -m pytest tests/ -q
```

## 4. Agent Rule

Add this to the active agent instructions:

```markdown
Before work: run `memory_os search "<topic>"`.
After code edits: run `python -m pytest tests/ -x -q`.
Before publishing: run `memory_os release-check --target public`.
```

## 5. Minimal Health Probe

```bash
memory_os search "memory graph"
memory_os eval run retrieval-relevance
memory_os storage advise
```

If all three commands work, the memory engine, retrieval eval loop, and storage
advisor are usable on the new machine.

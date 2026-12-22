"""Install the packaged engineering standards into a project and report drift.

Three artifacts per project: a readable copy of the checklist, a managed block in the agent
instruction files, and one policy node with its decision nodes in the memory graph.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from memory_os.core.config import now_local_iso
from memory_os.core.interfaces import IMemoryOSConfig
from memory_os.core.repository import MemoryRepository
from memory_os.core.storage import FileSystemMemoryStorage
from memory_os.standards import Standards, body_sha256, load_standards
from memory_os.toolkit.edge_ops import add_edges

DOC_RELPATH = "agent_context/ENGINEERING_STANDARDS.md"
POLICY_ID = "policy:engineering-standards"

BLOCK_START = "<!-- MEMORY_OS STANDARDS BLOCK START"
BLOCK_END = "<!-- MEMORY_OS STANDARDS BLOCK END -->"

_DOC_HEADER = re.compile(r"\A<!-- memory_os standards v(\d+) sha256:([0-9a-f]+)[^\n]*-->\n")
_BLOCK = re.compile(re.escape(BLOCK_START) + r" v(\d+).*?" + re.escape(BLOCK_END), re.DOTALL)

_POLICY_TAGS = [
    "ai-engineering", "agent-continuity", "agent-safety", "evaluation",
    "observability", "security", "workflow",
]

# (id, summary, tags). Decisions only: the checklist items stay in the document.
_DECISIONS: tuple[tuple[str, str, list[str]], ...] = (
    (
        "rule:standards-layering",
        "Standards layering: universal checklist = baseline; project AGENTS.md = adaptation and wins on "
        "conflict; hooks/tests/CI = enforcement; HANDSHAKE = continuity; Memory OS = durable verified decisions.",
        ["workflow", "agent-continuity"],
    ),
    (
        "rule:standards-solid",
        "SOLID boundaries: one responsibility per module, extend through interfaces, core never imports "
        "CLI/UI/toolkit/vendor code, no import cycles (standards section 21).",
        ["ai-engineering", "architecture"],
    ),
    (
        "rule:standards-unix",
        "UNIX principles: one command one job, data on stdout, diagnostics on stderr, meaningful exit codes, "
        "JSON output, dry-run for writes, deterministic results (standards section 22).",
        ["ai-engineering", "cli"],
    ),
    (
        "rule:standards-cross-platform",
        "macOS, Windows, Linux are equal targets: platform APIs behind adapters, explicit UTF-8, portable "
        "paths, CI on all three systems (standards section 23).",
        ["ai-engineering", "portability"],
    ),
    (
        "rule:standards-completion",
        "Task is complete only with evidence: tests pass, security impact reviewed, limitations documented, "
        "git state clear, handoff and memory updated (standards section 20).",
        ["workflow", "agent-continuity"],
    ),
)


@dataclass(frozen=True)
class ComponentStatus:
    component: str
    state: str  # current | missing | outdated | modified | newer | overridden

    @property
    def ok(self) -> bool:
        return self.state in {"current", "newer", "overridden"}

    def to_dict(self) -> dict[str, Any]:
        return {"component": self.component, "state": self.state, "ok": self.ok}


def render_document(standards: Standards) -> str:
    return (
        f"<!-- memory_os standards v{standards.version} sha256:{standards.sha256} - managed file, "
        "do not edit; project rules go to AGENTS.md -->\n" + standards.body
    )


def render_block(standards: Standards) -> str:
    return "\n".join([
        f"{BLOCK_START} v{standards.version} (managed by `memory_os standards install`) -->",
        "## Engineering Standards",
        "",
        f"Baseline: `{DOC_RELPATH}` ({len(standards.sections)} sections). Read only sections that match the task:",
        "",
        "- Any change: 1, 2, 18, 20. Code/architecture: 3, 17, 21 (SOLID), 22 (UNIX), 23 (macOS/Windows/Linux).",
        "- LLM/prompt/retrieval: 5-8, 11. Agent/tool: 9, 10, 12. Data/storage/release: 4, 13-16. Handoff: 19.",
        "- Print sections: `memory_os standards show --section 21 --section 22`.",
        "- Done = section 20 satisfied with evidence. Cite item ids (e.g. `23.5`) in reviews.",
        "- Project-specific rules in this file, outside this block, override the baseline; state why.",
        BLOCK_END,
    ])


def _document_state(path: Path, standards: Standards) -> str:
    if not path.is_file():
        return "missing"
    text = path.read_text(encoding="utf-8")
    header = _DOC_HEADER.match(text)
    if not header or body_sha256(text[header.end():]) != header.group(2):
        return "modified"
    if int(header.group(1)) > standards.version:
        return "newer"
    return "current" if header.group(2) == standards.sha256 else "outdated"


def _block_state(path: Path, standards: Standards) -> str:
    match = _BLOCK.search(path.read_text(encoding="utf-8")) if path.is_file() else None
    if not match:
        return "missing"
    if int(match.group(1)) > standards.version:
        return "newer"
    return "current" if match.group(0) == render_block(standards) else "outdated"


def _expected_nodes(standards: Standards) -> list[dict[str, Any]]:
    policy = {
        "id": POLICY_ID,
        "type": "policy",
        "summary": (
            f"Engineering standards v{standards.version}: {standards.title} plus SOLID, UNIX principles and "
            f"macOS/Windows/Linux support. Canonical text: {DOC_RELPATH}. Mandatory baseline for every task."
        ),
        "tags": _POLICY_TAGS,
    }
    rules = [{"id": i, "type": "rule", "summary": s, "tags": t} for i, s, t in _DECISIONS]
    return [
        # indexable=False: link-infer would tie generic wording to unrelated code nodes.
        {**node, "evidence": [DOC_RELPATH], "indexable": False}
        for node in [policy, *rules]
    ]


class StandardsInstaller:
    def __init__(self, config: IMemoryOSConfig, standards: Standards | None = None):
        self.root = config.root_dir
        self.config = config
        self.standards = standards or load_standards()
        self.repository = MemoryRepository(FileSystemMemoryStorage(), config)

    def _agent_files(self) -> list[Path]:
        """AGENTS.md always; CLAUDE.md only when the project has one that does not import AGENTS.md."""
        files = [self.root / "AGENTS.md"]
        claude = self.root / "CLAUDE.md"
        if claude.is_file() and "@AGENTS.md" not in claude.read_text(encoding="utf-8"):
            files.append(claude)
        return files

    def _raw_nodes(self) -> dict[str, dict[str, Any]]:
        rows = self.repository.storage.load_jsonl(self.config.memory_dir / "nodes.jsonl")
        return {row["id"]: row for row in rows if "id" in row}

    def _node_state(self, expected: dict[str, Any], actual: dict[str, Any] | None) -> str:
        if actual is None:
            return "missing"
        if actual.get("status") in {"stale", "superseded"}:
            return "overridden"
        return "current" if all(actual.get(k) == v for k, v in expected.items()) else "outdated"

    def _missing_edges(self) -> list[dict[str, Any]]:
        present = {(e.source, e.target, e.type) for e in self.repository.get_edges()}
        return [
            {"source": rule_id, "target": POLICY_ID, "type": "depends_on", "evidence": [DOC_RELPATH],
             "reason": "engineering standards"}
            for rule_id, _, _ in _DECISIONS
            if (rule_id, POLICY_ID, "depends_on") not in present
        ]

    def status(self) -> list[ComponentStatus]:
        document = _document_state(self.root / DOC_RELPATH, self.standards)
        result = [ComponentStatus(DOC_RELPATH, document)]
        result += [ComponentStatus(p.name, _block_state(p, self.standards)) for p in self._agent_files()]
        actual = self._raw_nodes()
        for node in _expected_nodes(self.standards):
            state = self._node_state(node, actual.get(node["id"]))
            # Nodes carry no version of their own; the document decides which side is ahead.
            if state == "outdated" and document == "newer":
                state = "newer"
            result.append(ComponentStatus(node["id"], state))
        if self._missing_edges():
            result.append(ComponentStatus("edges", "missing"))
        return result

    def install(self, agent_files: bool = True, force: bool = False, dry_run: bool = False) -> tuple[bool, list[str]]:
        """Bring the project to the packaged version. Returns (ok, actions); rerun is a no-op."""
        states = {item.component: item.state for item in self.status()}
        actions: list[str] = []
        verb = "would write" if dry_run else "wrote"

        document = states[DOC_RELPATH]
        if document == "newer":
            return True, [f"skipped: project has newer standards than this package (v{self.standards.version})"]
        if document == "modified" and not force:
            return False, [
                f"{DOC_RELPATH} was edited by hand; move project rules to AGENTS.md, then rerun with --force"
            ]
        if document != "current":
            if not dry_run:
                path = self.root / DOC_RELPATH
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(render_document(self.standards), encoding="utf-8")
            actions.append(f"{verb} {DOC_RELPATH} (v{self.standards.version})")

        for path in self._agent_files() if agent_files else []:
            if states[path.name] in {"missing", "outdated"}:
                if not dry_run:
                    self._write_block(path)
                actions.append(f"{verb} standards block in {path.name}")

        pending = [n for n in _expected_nodes(self.standards) if states[n["id"]] in {"missing", "outdated"}]
        current = self._raw_nodes()
        for node in pending:
            if not dry_run:
                self.repository.upsert_node({
                    **current.get(node["id"], {"status": "verified", "trust": "verified", "related_nodes": []}),
                    **node,
                    "freshness": now_local_iso(self.config),
                })
            actions.append(f"{verb} node {node['id']}")
        edges = self._missing_edges()
        if edges:
            if not dry_run:
                add_edges(self.repository, edges)
            actions.append(f"{verb} {len(edges)} edge(s) to {POLICY_ID}")
        return True, actions or [f"standards v{self.standards.version} already current"]

    def _write_block(self, path: Path) -> None:
        block = render_block(self.standards)
        text = path.read_text(encoding="utf-8") if path.is_file() else ""
        if _BLOCK.search(text):
            text = _BLOCK.sub(lambda _: block, text, count=1)
        else:
            text = (text.rstrip() + "\n\n" if text.strip() else "") + block + "\n"
        path.write_text(text, encoding="utf-8")

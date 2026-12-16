"""Stdlib polyglot adapters for JS/TS, SQL, Markdown, and TOML/JSON indexing."""

from __future__ import annotations

import fnmatch
import json
import os
import re
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from memory_os.core.file_policy import classify_private_path, load_export_ignore_patterns
from memory_os.core.patch import RelationPatch
from memory_os.core.safe_id import node_id_slug
from memory_os.core.toml_compat import load_toml_text

MAX_INDEXABLE_FILE_BYTES = 1 * 1024 * 1024

JS_TS_SUFFIXES: Set[str] = {".js", ".jsx", ".ts", ".tsx", ".mjs"}
SQL_SUFFIXES: Set[str] = {".sql"}
MARKDOWN_SUFFIXES: Set[str] = {".md"}
CONFIG_SUFFIXES: Set[str] = {".toml", ".json"}
POLYGLOT_SUFFIXES: Set[str] = {".py"} | JS_TS_SUFFIXES | SQL_SUFFIXES | MARKDOWN_SUFFIXES | CONFIG_SUFFIXES

DEFAULT_IGNORED_DIRS: Set[str] = {
    ".git", ".venv", "venv", "env", "node_modules", "__pycache__",
    "dist", "build", "memory", "agent_context", ".pytest_cache",
    ".mypy_cache", ".ruff_cache", "site-packages", "vendor",
    ".tox", ".eggs", ".next", ".nuxt", "target", "coverage",
}

DEFAULT_IGNORED_FILES: Set[str] = {
    "memory_os.config.json", "package-lock.json", "yarn.lock", "pnpm-lock.yaml",
}

_RE_JS_IMPORT = re.compile(
    r"""(?:import\s+(?:[^;]*?\s+from\s+)?|require\s*\(\s*)['"]([^'"]+)['"]"""
)
_RE_JS_CLASS = re.compile(r"\b(?:export\s+(?:default\s+)?)?class\s+([A-Za-z_$][A-Za-z0-9_$]*)\b")
_RE_JS_FUNC = re.compile(r"\b(?:export\s+(?:default\s+)?)?(?:async\s+)?function\s+([A-Za-z_$][A-Za-z0-9_$]*)\s*\(")
_RE_JS_CONST = re.compile(r"\bexport\s+(?:default\s+)?const\s+([A-Za-z_$][A-Za-z0-9_$]*)\s*=\s*([^\n;]*)")

_RE_SQL_CREATE = re.compile(
    r"(?is)\bCREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?(?:[`\"\[]?[A-Za-z_][A-Za-z0-9_]*[`\"\]]?\.)?[`\"\[]?([A-Za-z_][A-Za-z0-9_]*)[`\"\]]?\s*\((.*?)\)\s*;"
)
_RE_SQL_REFS = re.compile(
    r"(?i)\bREFERENCES\s+(?:[`\"\[]?[A-Za-z_][A-Za-z0-9_]*[`\"\]]?\.)?[`\"\[]?([A-Za-z_][A-Za-z0-9_]*)[`\"\]]?"
)
_RE_SQL_ALTER = re.compile(
    r"(?is)\bALTER\s+TABLE\s+(?:[`\"\[]?[A-Za-z_][A-Za-z0-9_]*[`\"\]]?\.)?[`\"\[]?([A-Za-z_][A-Za-z0-9_]*)[`\"\]]?\b([^;]*);"
)

_RE_MD_HEADING = re.compile(r"^(#{1,3})\s+(.+?)\s*#*\s*$")
_RE_MD_LINK = re.compile(r"\[([^\]]+)\]\(([^)\s]+)\)")


def _node_patch(
    node_id: str,
    node_type: str,
    summary: str,
    uri: str,
    domain: str,
    protocol: int,
    reason: str,
) -> RelationPatch:
    return RelationPatch(
        operation="upsert_node",
        source="",
        target=node_id,
        type=node_type,
        domain=domain,
        confidence=0.95,
        evidence=[uri],
        reason=reason,
        created_by_protocol=protocol,
        required_verification_protocol=protocol,
        payload={"summary": summary},
    )


def _edge_patch(
    source: str,
    target: str,
    rel_type: str,
    uri: str,
    domain: str,
    protocol: int,
    reason: str,
) -> RelationPatch:
    return RelationPatch(
        operation="upsert_edge",
        source=source,
        target=target,
        type=rel_type,
        domain=domain,
        confidence=0.95,
        evidence=[uri],
        reason=reason,
        created_by_protocol=protocol,
        required_verification_protocol=protocol,
        payload={"origin": "EXTRACTED"},
    )


def _file_patch(uri: str, domain: str, protocol: int, label: str = "Code file") -> Tuple[str, RelationPatch]:
    file_id = f"file:{node_id_slug(uri)}"
    patch = RelationPatch(
        operation="upsert_node",
        source="",
        target=file_id,
        type="file",
        domain=domain,
        confidence=1.0,
        evidence=[uri],
        reason=f"polyglot:{domain} (EXTRACTED)",
        created_by_protocol=protocol,
        required_verification_protocol=protocol,
        payload={"summary": f"{label} {uri}", "file_path": uri},
    )
    return file_id, patch


def _try_parse_js_ts_treesitter(content: str, suffix: str) -> Optional[Dict[str, List[str]]]:
    """Optional tree-sitter backend; returns None when unavailable."""
    try:
        import tree_sitter  # type: ignore[import-not-found]
        if suffix in {".ts", ".tsx"}:
            import tree_sitter_typescript as ts_lang  # type: ignore[import-not-found]
            lang_fn = ts_lang.language_tsx if suffix == ".tsx" else ts_lang.language_typescript
        else:
            import tree_sitter_javascript as js_lang  # type: ignore[import-not-found]
            lang_fn = js_lang.language
        language = tree_sitter.Language(lang_fn())
        parser = tree_sitter.Parser(language)
        tree = parser.parse(content.encode("utf-8"))
    except (ImportError, AttributeError, TypeError, ValueError):
        return None

    classes: List[str] = []
    functions: List[str] = []
    constants: List[str] = []
    imports: List[str] = []

    stack = [tree.root_node]
    while stack:
        node = stack.pop()
        ntype = node.type
        if ntype == "class_declaration":
            name = node.child_by_field_name("name")
            if name:
                classes.append(name.text.decode("utf-8", errors="ignore"))
        elif ntype == "function_declaration":
            name = node.child_by_field_name("name")
            if name:
                functions.append(name.text.decode("utf-8", errors="ignore"))
        elif ntype == "import_statement":
            src = node.child_by_field_name("source")
            if src:
                imports.append(src.text.decode("utf-8", errors="ignore").strip("'\""))
        elif ntype == "variable_declarator":
            name = node.child_by_field_name("name")
            val = node.child_by_field_name("value")
            if name and val and val.type in {"arrow_function", "function_expression"}:
                functions.append(name.text.decode("utf-8", errors="ignore"))
        stack.extend(reversed(node.children))

    return {
        "classes": sorted(set(classes)),
        "functions": sorted(set(functions)),
        "constants": sorted(set(constants)),
        "imports": sorted(set(imports)),
    }


def extract_js_ts_symbols(content: str, suffix: str) -> Dict[str, List[str]]:
    """Extract classes, functions, exported constants, and imports from JS/TS."""
    ts_result = _try_parse_js_ts_treesitter(content, suffix)
    if ts_result is not None:
        return ts_result

    classes = sorted(set(_RE_JS_CLASS.findall(content)))
    functions = set(_RE_JS_FUNC.findall(content))
    constants: Set[str] = set()
    for name, rhs in _RE_JS_CONST.findall(content):
        if "=>" in rhs or rhs.strip().startswith("function"):
            functions.add(name)
        else:
            constants.add(name)
    imports = sorted(set(_RE_JS_IMPORT.findall(content)))
    return {
        "classes": classes,
        "functions": sorted(functions),
        "constants": sorted(constants),
        "imports": imports,
    }


def parse_js_ts_patches(resource_uri: str, content: str, protocol_level: int = 4) -> List[RelationPatch]:
    suffix = Path(resource_uri).suffix.lower()
    symbols = extract_js_ts_symbols(content, suffix)
    reason = "polyglot:js_ts (EXTRACTED)"
    file_id, file_patch = _file_patch(resource_uri, "js_ts", protocol_level)
    patches: List[RelationPatch] = [file_patch]

    for cls_name in symbols["classes"]:
        cid = f"class:{node_id_slug(f'{resource_uri}:{cls_name}')}"
        patches.append(_node_patch(cid, "class", f"Class {cls_name}", resource_uri, "js_ts", protocol_level, reason))
        patches.append(_edge_patch(file_id, cid, "contains", resource_uri, "js_ts", protocol_level, reason))

    for fn_name in symbols["functions"]:
        fid = f"function:{node_id_slug(f'{resource_uri}:{fn_name}')}"
        patches.append(_node_patch(fid, "function", f"Function {fn_name}", resource_uri, "js_ts", protocol_level, reason))
        patches.append(_edge_patch(file_id, fid, "contains", resource_uri, "js_ts", protocol_level, reason))

    for const_name in symbols["constants"]:
        vid = f"variable:{node_id_slug(f'{resource_uri}:{const_name}')}"
        patches.append(_node_patch(vid, "variable", f"Exported const {const_name}", resource_uri, "js_ts", protocol_level, reason))
        patches.append(_edge_patch(file_id, vid, "contains", resource_uri, "js_ts", protocol_level, reason))

    for dep in symbols["imports"]:
        dep_id = f"module:{node_id_slug(dep)}"
        patches.append(_node_patch(dep_id, "module", f"Module {dep}", resource_uri, "js_ts", protocol_level, reason))
        patches.append(_edge_patch(file_id, dep_id, "depends_on", resource_uri, "js_ts", protocol_level, reason))

    return patches


def parse_sql_patches(resource_uri: str, content: str, protocol_level: int = 4) -> List[RelationPatch]:
    reason = "polyglot:sql (EXTRACTED)"
    file_id, file_patch = _file_patch(resource_uri, "sql", protocol_level, label="SQL file")
    patches: List[RelationPatch] = [file_patch]
    seen_tables: Set[str] = set()

    def _ensure_table(name: str) -> str:
        tid = f"table:{node_id_slug(name.lower())}"
        if tid not in seen_tables:
            seen_tables.add(tid)
            patches.append(_node_patch(tid, "table", f"SQL table {name}", resource_uri, "sql", protocol_level, reason))
        return tid

    for table_name, body in _RE_SQL_CREATE.findall(content):
        tid = _ensure_table(table_name)
        patches.append(_edge_patch(file_id, tid, "contains", resource_uri, "sql", protocol_level, reason))
        for ref_table in _RE_SQL_REFS.findall(body):
            ref_id = _ensure_table(ref_table)
            if ref_id != tid:
                patches.append(_edge_patch(tid, ref_id, "depends_on", resource_uri, "sql", protocol_level, reason))

    for table_name, alter_body in _RE_SQL_ALTER.findall(content):
        tid = _ensure_table(table_name)
        for ref_table in _RE_SQL_REFS.findall(alter_body):
            ref_id = _ensure_table(ref_table)
            if ref_id != tid:
                patches.append(_edge_patch(tid, ref_id, "depends_on", resource_uri, "sql", protocol_level, reason))

    return patches


def _normalize_md_target(resource_uri: str, raw_target: str) -> Optional[str]:
    target = raw_target.split("#", 1)[0].split("?", 1)[0].strip()
    if not target or target.startswith(("http://", "https://", "mailto:", "javascript:", "/")):
        return None
    parent = Path(resource_uri).parent
    combined = (parent / target).as_posix()
    parts: List[str] = []
    for part in combined.split("/"):
        if part in {"", "."}:
            continue
        if part == "..":
            if parts:
                parts.pop()
            else:
                return None
        else:
            parts.append(part)
    return "/".join(parts) if parts else None


def parse_markdown_patches(resource_uri: str, content: str, protocol_level: int = 4) -> List[RelationPatch]:
    headings: List[str] = []
    links: List[str] = []
    in_fence = False
    for line in content.splitlines():
        if line.strip().startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        h_match = _RE_MD_HEADING.match(line)
        if h_match:
            headings.append(h_match.group(2).strip())
        for _, raw_target in _RE_MD_LINK.findall(line):
            norm = _normalize_md_target(resource_uri, raw_target)
            if norm and norm != resource_uri:
                links.append(norm)

    if not headings and not links:
        return []

    reason = "polyglot:markdown (EXTRACTED)"
    file_id, file_patch = _file_patch(resource_uri, "markdown", protocol_level, label="Markdown doc")
    patches: List[RelationPatch] = [file_patch]

    for heading in dict.fromkeys(headings[:40]):
        sid = f"section:{node_id_slug(f'{resource_uri}:{heading}')}"
        patches.append(_node_patch(sid, "section", f"Section {heading} ({resource_uri})", resource_uri, "markdown", protocol_level, reason))
        patches.append(_edge_patch(file_id, sid, "contains", resource_uri, "markdown", protocol_level, reason))

    for target_path in dict.fromkeys(links[:40]):
        target_id = f"file:{node_id_slug(target_path)}"
        if target_id != file_id:
            patches.append(_node_patch(target_id, "file", f"Linked file {target_path}", resource_uri, "markdown", protocol_level, reason))
            patches.append(_edge_patch(file_id, target_id, "depends_on", resource_uri, "markdown", protocol_level, reason))

    return patches


def parse_config_patches(resource_uri: str, content: str, protocol_level: int = 4) -> List[RelationPatch]:
    suffix = Path(resource_uri).suffix.lower()
    try:
        parsed = load_toml_text(content) if suffix == ".toml" else json.loads(content)
    except (ValueError, KeyError, TypeError):
        return []
    if not isinstance(parsed, dict) or not parsed:
        return []

    reason = f"polyglot:{suffix.lstrip('.')} (EXTRACTED)"
    file_id, file_patch = _file_patch(resource_uri, "config", protocol_level, label="Config file")
    patches: List[RelationPatch] = [file_patch]

    for key in list(parsed.keys())[:50]:
        key_str = str(key)
        cid = f"config:{node_id_slug(f'{resource_uri}:{key_str}')}"
        patches.append(_node_patch(cid, "config", f"Config section {key_str} in {resource_uri}", resource_uri, "config", protocol_level, reason))
        patches.append(_edge_patch(file_id, cid, "contains", resource_uri, "config", protocol_level, reason))

    return patches


def parse_polyglot_patches(resource_uri: str, content: str, protocol_level: int = 4) -> List[RelationPatch]:
    suffix = Path(resource_uri).suffix.lower()
    if suffix in JS_TS_SUFFIXES:
        return parse_js_ts_patches(resource_uri, content, protocol_level=protocol_level)
    if suffix in SQL_SUFFIXES:
        return parse_sql_patches(resource_uri, content, protocol_level=protocol_level)
    if suffix in MARKDOWN_SUFFIXES:
        return parse_markdown_patches(resource_uri, content, protocol_level=protocol_level)
    if suffix in CONFIG_SUFFIXES:
        return parse_config_patches(resource_uri, content, protocol_level=protocol_level)
    return []


def load_gitignore_patterns(project_root: Path) -> List[str]:
    gitignore = project_root / ".gitignore"
    if not gitignore.is_file():
        return []
    try:
        lines = gitignore.read_text(encoding="utf-8", errors="ignore").splitlines()
    except OSError:
        return []
    patterns: List[str] = []
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#") or line.startswith("!"):
            continue
        pat = line.strip("/")
        if pat:
            patterns.append(pat)
    return patterns


def _is_ignored_dir(dirname: str, rel_posix: str, gitignore_patterns: Optional[List[str]] = None) -> bool:
    low = dirname.lower()
    if low in DEFAULT_IGNORED_DIRS or low.startswith("venv") or low.endswith(".egg-info"):
        return True
    for pat in gitignore_patterns or []:
        if fnmatch.fnmatch(dirname, pat) or fnmatch.fnmatch(rel_posix, pat):
            return True
    return False


def is_ignored_path(rel_path: Path, gitignore_patterns: Optional[List[str]] = None) -> bool:
    parts = rel_path.parts
    for idx, part in enumerate(parts[:-1]):
        if _is_ignored_dir(part, "/".join(parts[: idx + 1]), gitignore_patterns):
            return True
    if rel_path.name in DEFAULT_IGNORED_FILES:
        return True
    rel_posix = rel_path.as_posix()
    for pat in gitignore_patterns or []:
        if fnmatch.fnmatch(rel_posix, pat) or fnmatch.fnmatch(rel_path.name, pat):
            return True
        if any(fnmatch.fnmatch(part, pat) for part in parts):
            return True
    return False


def is_safe_indexable_file(path: Path, max_bytes: int = MAX_INDEXABLE_FILE_BYTES) -> bool:
    """Return True if file exists, fits under max_bytes, and contains no NUL bytes."""
    try:
        if path.stat().st_size > max_bytes:
            return False
        with path.open("rb") as fh:
            if b"\x00" in fh.read(8192):
                return False
        return True
    except OSError:
        return False


def collect_project_files(
    source_root: Path,
    project_root: Path,
    suffixes: Optional[Iterable[str]] = None,
) -> List[Path]:
    allowed_suffixes = {s.lower() for s in (suffixes or POLYGLOT_SUFFIXES)}
    resolved_root = project_root.resolve()
    resolved_source = source_root.resolve()
    gitignore_patterns = load_gitignore_patterns(resolved_root)
    export_ignore = load_export_ignore_patterns(resolved_root)
    collected: List[Path] = []

    for dirpath, dirnames, filenames in os.walk(resolved_source, followlinks=False):
        cur_dir = Path(dirpath)
        kept_dirs: List[str] = []
        for dname in sorted(dirnames):
            cand = cur_dir / dname
            if cand.is_symlink():
                continue
            try:
                rel_dir = cand.relative_to(resolved_root).as_posix()
            except ValueError:
                continue
            if not _is_ignored_dir(dname, rel_dir, gitignore_patterns):
                kept_dirs.append(dname)
        dirnames[:] = kept_dirs

        for fname in sorted(filenames):
            fpath = cur_dir / fname
            if fpath.suffix.lower() not in allowed_suffixes:
                continue
            try:
                resolved = fpath.resolve()
                rel = resolved.relative_to(resolved_root)
            except (OSError, ValueError):
                continue
            if is_ignored_path(rel, gitignore_patterns):
                continue
            if classify_private_path(rel.as_posix(), export_ignore_patterns=export_ignore):
                continue
            if not is_safe_indexable_file(resolved):
                continue
            collected.append(resolved)
    return collected

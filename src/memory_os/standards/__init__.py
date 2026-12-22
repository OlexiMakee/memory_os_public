"""Engineering standards shipped with the package: parsing only, no project writes."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from functools import cache
from pathlib import Path

CHECKLIST_PATH = Path(__file__).resolve().parent / "checklist.md"

_FRONTMATTER = re.compile(r"\A---\n(.*?)\n---\n", re.DOTALL)
_SECTION = re.compile(r"^## (\d+)\. (.+)$", re.MULTILINE)
_ITEM = re.compile(r"^- \[ \] (.+)$", re.MULTILINE)


@dataclass(frozen=True)
class Section:
    number: int
    title: str
    items: tuple[str, ...]

    def to_dict(self) -> dict:
        return {
            "section": self.number,
            "title": self.title,
            "items": [{"id": f"{self.number}.{i}", "text": text} for i, text in enumerate(self.items, 1)],
        }


@dataclass(frozen=True)
class Standards:
    version: int
    title: str
    body: str
    sections: tuple[Section, ...]

    @property
    def sha256(self) -> str:
        return body_sha256(self.body)


def body_sha256(body: str) -> str:
    return hashlib.sha256(body.strip().encode("utf-8")).hexdigest()[:16]


def parse_standards(text: str) -> Standards:
    match = _FRONTMATTER.match(text)
    if not match:
        raise ValueError("standards checklist has no frontmatter")
    meta = dict(line.split(": ", 1) for line in match.group(1).splitlines())
    body = text[match.end():]
    # re.split with two groups yields [preamble, number, title, content, number, ...]
    parts = _SECTION.split(body)[1:]
    sections = tuple(
        Section(int(number), title.strip(), tuple(_ITEM.findall(content)))
        for number, title, content in zip(parts[::3], parts[1::3], parts[2::3], strict=True)
    )
    return Standards(int(meta["version"]), meta["title"], body, sections)


@cache
def load_standards() -> Standards:
    return parse_standards(CHECKLIST_PATH.read_text(encoding="utf-8"))

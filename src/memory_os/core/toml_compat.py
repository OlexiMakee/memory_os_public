"""Single TOML entry point: architecture.toml restricts raw tomllib imports to this module."""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Any


def load_toml_text(text: str) -> dict[str, Any]:
    return tomllib.loads(text)


def load_toml_path(path: Path) -> dict[str, Any]:
    with Path(path).open("rb") as fh:
        return tomllib.load(fh)

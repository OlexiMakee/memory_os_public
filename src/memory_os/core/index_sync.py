"""Lets core trigger search index updates without importing the search module.

`memory_os/__init__.py` registers the implementation, so importing any part of
the package is enough to have it in place.
"""

import sqlite3
from collections.abc import Callable, Iterable
from typing import Any, Protocol

from memory_os.core.exceptions import SchemaVersionError
from memory_os.core.logger import get_logger

logger = get_logger(__name__)


class IndexSyncer(Protocol):
    def incremental_sync(self, patch: Any) -> None:
        """Bring the search index up to date with one applied patch."""


_factory: Callable[[Any], IndexSyncer] | None = None
_index_is_stale = False


def register_index_syncer(factory: Callable[[Any], IndexSyncer]) -> None:
    """`factory` receives the MemoryRepository whose graph changed."""
    global _factory
    _factory = factory


def index_is_stale() -> bool:
    """Whether this process saved a change that it could not index."""
    return _index_is_stale


def sync_index(repository: Any, patches: Iterable[Any]) -> None:
    """Index patches that are already saved in the JSONL files.

    A failure is reported, not raised: raising would abort the rest of the command (events, edges)
    and make a saved change look lost, so callers would repeat it. The CLI still exits with 1.
    """
    global _index_is_stale
    if _factory is None:
        raise RuntimeError("no index syncer registered; import memory_os first")
    syncer = _factory(repository)
    try:
        for patch in patches:
            syncer.incremental_sync(patch)
    except (sqlite3.Error, SchemaVersionError) as exc:
        _index_is_stale = True
        logger.error(
            f"The change is saved in the JSONL files, but the search index was not updated: {exc}. "
            "Do not repeat the command; fix the cause and run 'memory_os sync'."
        )

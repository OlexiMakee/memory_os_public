"""Lets core trigger search index updates without importing the search module.

`memory_os/__init__.py` registers the implementation, so importing any part of
the package is enough to have it in place.
"""

from collections.abc import Callable, Iterable
from typing import Any, Protocol


class IndexSyncer(Protocol):
    def incremental_sync(self, patch: Any) -> None:
        """Bring the search index up to date with one applied patch."""


_factory: Callable[[Any], IndexSyncer] | None = None


def register_index_syncer(factory: Callable[[Any], IndexSyncer]) -> None:
    """`factory` receives the MemoryRepository whose graph changed."""
    global _factory
    _factory = factory


def sync_index(repository: Any, patches: Iterable[Any]) -> None:
    if _factory is None:
        raise RuntimeError("no index syncer registered; import memory_os first")
    syncer = _factory(repository)
    for patch in patches:
        syncer.incremental_sync(patch)

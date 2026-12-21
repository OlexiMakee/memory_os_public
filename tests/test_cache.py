from memory_os.core.config import MemoryOSConfig
from memory_os.modules.search import MemorySearcher


def test_repeated_search_returns_same_hits():
    searcher = MemorySearcher(MemoryOSConfig())
    first = searcher.search_memory("test")
    second = searcher.search_memory("test")
    assert second == first

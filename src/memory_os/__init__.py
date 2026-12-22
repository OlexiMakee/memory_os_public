"""
Memory OS — Portable Agent Memory Kernel
No Flask dependency. Stdlib only (+ optional lazy LLM adapter).
"""
from memory_os.core.core import MemoryOS
from memory_os.core.telemetry import TelemetryRecorder
from memory_os.modules.versioner import PromptVersioner
from memory_os.modules.context import ContextRegistry
from memory_os.modules.optimizer import RouteOptimizer
from memory_os.core.prompt_formatter import (
    wrap_in_xml,
    format_user_profile,
    markdown_table_to_html,
    compress_dialog,
    strip_whitespace_noise,
)
from memory_os.core.config import MemoryOSConfig
from memory_os.modules.validator import MemoryValidator
from memory_os.modules.compactor import MemoryCompactor
from memory_os.modules.lifecycle import LifecycleManager
from memory_os.modules.search import MemorySearcher
from memory_os.core.interfaces import IMemoryOSConfig, IMemoryStorage, ILlmProviderService
from memory_os.core.storage import FileSystemMemoryStorage
from memory_os.core.llm_service import DefaultLlmProviderService
from memory_os.core.adapters import (
    IDomainAdapter,
    AstDomainAdapter,
    GrepDomainAdapter,
    CodebaseDomainAdapter,
    DomainAdapterRegistry,
    DomainAdapterIngestor,
    DomainIngestResult,
)
from memory_os.core.index_sync import register_index_syncer

register_index_syncer(lambda repository: MemorySearcher(config=repository.config, repository=repository))

__all__ = [
    "MemoryOS",
    "TelemetryRecorder",
    "PromptVersioner",
    "ContextRegistry",
    "RouteOptimizer",
    "wrap_in_xml",
    "format_user_profile",
    "markdown_table_to_html",
    "compress_dialog",
    "strip_whitespace_noise",
    "MemoryOSConfig",
    "MemoryValidator",
    "MemoryCompactor",
    "LifecycleManager",
    "MemorySearcher",
    "IMemoryOSConfig",
    "IMemoryStorage",
    "ILlmProviderService",
    "FileSystemMemoryStorage",
    "DefaultLlmProviderService",
    "IDomainAdapter",
    "AstDomainAdapter",
    "GrepDomainAdapter",
    "CodebaseDomainAdapter",
    "DomainAdapterRegistry",
    "DomainAdapterIngestor",
    "DomainIngestResult",
]

class MemoryOSError(Exception):
    """Base exception for all Memory OS errors."""
    pass

class ConfigNotFoundError(MemoryOSError):
    """Raised when the Memory OS config file cannot be found."""
    pass

class ConfigInvalidError(MemoryOSError):
    """Raised when the config file exists but cannot be read or parsed."""

class StorageError(MemoryOSError):
    """Raised when there is an issue reading from or writing to storage."""
    pass

class SchemaVersionError(StorageError):
    """Raised when the SQLite database was written by a newer memory_os."""

class ValidationError(MemoryOSError):
    """Raised when a task capsule, node, or edge fails schema validation."""
    pass

class GraphIntegrityError(MemoryOSError):
    """Raised when graph invariants are violated (e.g., missing related nodes)."""
    pass

class TelemetryBudgetExceeded(MemoryOSError):
    """Raised when telemetry is disabled or a hard cap blocks further writes."""
    pass

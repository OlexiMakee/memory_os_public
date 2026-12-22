"""One id for everything a single command or daemon job does."""

import os
import uuid
from datetime import datetime, UTC

from memory_os.core.safe_id import validate_safe_id

RUN_ID_ENV = "MEMORY_OS_RUN_ID"


def new_run_id() -> str:
    """Start a new run. Kept in the environment so threads and child processes report the same id."""
    run_id = f"run-{datetime.now(UTC):%Y%m%dT%H%M%S}-{uuid.uuid4().hex[:8]}"
    os.environ[RUN_ID_ENV] = run_id
    return run_id


def current_run_id() -> str:
    """The id set by the caller (an agent, a parent process), or a new one."""
    run_id = os.environ.get(RUN_ID_ENV)
    return validate_safe_id(run_id, RUN_ID_ENV) if run_id else new_run_id()

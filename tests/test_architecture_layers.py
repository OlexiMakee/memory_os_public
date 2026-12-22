import ast
from pathlib import Path

import pytest

from memory_os import MemoryOSConfig
from memory_os.core import index_sync
from memory_os.toolkit.release_check import ReleaseChecker, layer_violations

ORDER = ["core", "modules", "memory_os", "toolkit", "cli"]


def test_package_has_no_upward_imports() -> None:
    root = Path(__file__).parents[1]
    check = ReleaseChecker(MemoryOSConfig(str(root / "memory_os.config.json")))._check_architectural_boundaries()
    assert check.ok, check.detail


@pytest.mark.parametrize(("path", "code", "target"), [
    ("core/a.py", "from memory_os.toolkit.x import y", "toolkit"),
    ("core/a.py", "import memory_os.modules.search", "modules"),
    ("core/a.py", "def f():\n    from memory_os.modules import search", "modules"),
    ("core/a.py", "from memory_os import MemoryOSConfig", "memory_os"),
    ("core/a.py", "from memory_os import toolkit", "toolkit"),
    ("core/a.py", "from ..toolkit import x", "toolkit"),
    ("core/a.py", "from .. import toolkit", "toolkit"),
    ("core/a.py", "from . import b", None),
    ("core/a.py", "from .b import c", None),
    ("core/a.py", "import json", None),
    ("toolkit/a.py", "from memory_os import MemoryOSConfig", None),
    ("toolkit/a.py", "from memory_os.core.b import c", None),
    ("toolkit/sub/a.py", "from ...cli import main", "cli"),
    ("__main__.py", "from memory_os.cli import main", None),
])
def test_layer_violations(path: str, code: str, target: str | None) -> None:
    found = layer_violations(ast.parse(code), Path(path), ORDER)
    assert [reason.split()[-1] for _, reason in found] == ([target] if target else [])


def test_index_sync_without_a_registered_syncer_fails_loudly(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(index_sync, "_factory", None)
    with pytest.raises(RuntimeError, match="index syncer"):
        index_sync.sync_index(object(), [])

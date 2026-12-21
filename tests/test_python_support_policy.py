import importlib.util
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / ".github" / "scripts" / "python_versions.py"
_spec = importlib.util.spec_from_file_location("python_versions", SCRIPT)
pv = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pv)


def _pyproject(floor: str, minors: list[int]) -> dict:
    classifiers = ["Programming Language :: Python :: 3"]
    classifiers += [f"Programming Language :: Python :: 3.{m}" for m in minors]
    return {"project": {"requires-python": f">={floor}", "classifiers": classifiers}}


def test_repo_pyproject_is_consistent():
    assert pv.check(pv.load_pyproject()) == []


def test_matrix_sorts_numerically_and_names_next_prerelease():
    out = pv.matrix(_pyproject("3.9", [10, 9, 11]))
    assert out["versions"] == '["3.9", "3.10", "3.11"]'
    assert out["newest"] == "3.11"
    assert out["next"] == "3.12"


@pytest.mark.parametrize(
    ("floor", "minors", "needle"),
    [
        ("3.12", [11, 12], "floor 3.12 != lowest classifier 3.11"),
        ("3.11", [11, 13], "contiguous"),
    ],
)
def test_check_rejects_drift(floor, minors, needle):
    assert any(needle in e for e in pv.check(_pyproject(floor, minors)))


def test_check_rejects_non_floor_specifier():
    with pytest.raises(ValueError, match="plain '>=3.X' floor"):
        pv.floor_version({"project": {"requires-python": ">=3.11,<4"}})


def test_audit_flags_eol_floor_and_missing_stable_release():
    cycle = {
        "3.17": {"status": "feature"},
        "3.16": {"status": "bugfix"},
        "3.15": {"status": "bugfix"},
        "3.11": {"status": "end-of-life"},
    }
    problems = pv.audit(_pyproject("3.11", [11, 12, 13, 14, 15]), cycle)
    assert problems == [
        "3.11 is end-of-life: raise requires-python past it and drop its classifier",
        "3.16 is released: add its classifier to pyproject.toml",
    ]


def test_audit_ignores_prereleases():
    cycle = {"3.16": {"status": "prerelease"}, "3.15": {"status": "bugfix"}}
    assert pv.audit(_pyproject("3.15", [15]), cycle) == []

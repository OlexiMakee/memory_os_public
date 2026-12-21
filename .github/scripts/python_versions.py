"""Python support policy, derived from pyproject.toml so a version bump touches one file.

pyproject.toml is the single source of truth:
  - requires-python  = the oldest supported minor (floor)
  - classifiers      = every supported minor, floor..newest, contiguous

Subcommands:
  check   offline: pyproject is internally consistent (CI, every run)
  matrix  offline: emit the CI matrix as GitHub Actions outputs
  audit   online:  compare against python.org's release cycle; fails when the
          floor is end-of-life or a stable release is missing (scheduled CI)
"""

from __future__ import annotations

import json
import os
import re
import sys
import tomllib
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RELEASE_CYCLE_URL = "https://peps.python.org/api/release-cycle.json"
_CLASSIFIER = re.compile(r"^Programming Language :: Python :: (3\.\d+)$")
_FLOOR = re.compile(r"^>=\s*(3\.\d+)$")


def _key(version: str) -> tuple[int, int]:
    major, minor = version.split(".")
    return int(major), int(minor)


def _fmt(key: tuple[int, int]) -> str:
    return f"{key[0]}.{key[1]}"


def load_pyproject(root: Path = ROOT) -> dict:
    with (root / "pyproject.toml").open("rb") as fh:
        return tomllib.load(fh)


def supported_versions(pyproject: dict) -> list[str]:
    found = [m.group(1) for c in pyproject["project"]["classifiers"] if (m := _CLASSIFIER.match(c))]
    return sorted(found, key=_key)


def floor_version(pyproject: dict) -> str:
    spec = pyproject["project"]["requires-python"].strip()
    match = _FLOOR.match(spec)
    if not match:
        raise ValueError(f"requires-python must be a plain '>=3.X' floor, got {spec!r}")
    return match.group(1)


def check(pyproject: dict) -> list[str]:
    errors = []
    versions = supported_versions(pyproject)
    if not versions:
        return ["no 'Programming Language :: Python :: 3.X' classifiers"]
    floor = floor_version(pyproject)
    if versions[0] != floor:
        errors.append(f"requires-python floor {floor} != lowest classifier {versions[0]}")
    keys = [_key(v) for v in versions]
    expected = [(3, m) for m in range(keys[0][1], keys[-1][1] + 1)]
    if keys != expected:
        errors.append(f"classifiers must be contiguous: have {versions}, want {[_fmt(k) for k in expected]}")
    return errors


def matrix(pyproject: dict) -> dict[str, str]:
    versions = supported_versions(pyproject)
    newest = _key(versions[-1])
    return {
        "versions": json.dumps(versions),
        "newest": versions[-1],
        "next": _fmt((newest[0], newest[1] + 1)),
    }


def audit(pyproject: dict, cycle: dict) -> list[str]:
    """Statuses in python.org's release-cycle.json: feature, prerelease, bugfix, security, end-of-life."""
    supported = set(supported_versions(pyproject))
    released = {v for v, info in cycle.items() if info["status"] in ("bugfix", "security")}
    problems = []
    for version in sorted(supported, key=_key):
        status = cycle.get(version, {}).get("status")
        if status == "end-of-life":
            problems.append(
                f"{version} is end-of-life: raise requires-python past it and drop its classifier"
            )
    for version in sorted(released - supported, key=_key):
        if _key(version) > _key(max(supported, key=_key)):
            problems.append(f"{version} is released: add its classifier to pyproject.toml")
    return problems


def _fetch_cycle() -> dict:
    with urllib.request.urlopen(RELEASE_CYCLE_URL, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def main(argv: list[str]) -> int:
    command = argv[1] if len(argv) > 1 else "check"
    pyproject = load_pyproject()
    if command == "check":
        problems = check(pyproject)
    elif command == "audit":
        problems = check(pyproject) + audit(pyproject, _fetch_cycle())
    elif command == "matrix":
        outputs = matrix(pyproject)
        lines = "".join(f"{k}={v}\n" for k, v in outputs.items())
        target = os.environ.get("GITHUB_OUTPUT")
        if target:
            with open(target, "a", encoding="utf-8") as fh:
                fh.write(lines)
        sys.stdout.write(lines)
        return 0
    else:
        sys.stderr.write(f"unknown command {command!r}; use check, matrix or audit\n")
        return 2
    for problem in problems:
        print(f"::error title=Python support policy::{problem}")
    if not problems:
        print(f"ok: supported {supported_versions(pyproject)}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

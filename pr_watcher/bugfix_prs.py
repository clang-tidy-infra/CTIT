"""Find llvm-project pull requests that fix existing clang-tidy checks.

Such a pull request changes nothing but the sources of existing checks, so a
run of each changed check against unpatched LLVM shows what the fix changes.
Shared code would change other checks too, and those would go untested.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, TypeAlias

CheckName: TypeAlias = str  # e.g. "bugprone-argument-comment"
PullFile: TypeAlias = dict[str, Any]  # one entry of GET /pulls/{n}/files
CheckRun: TypeAlias = dict[str, Any]  # one entry of GET /commits/{sha}/check-runs
Resolver: TypeAlias = Callable[[str], set[CheckName]]

# LLVM's CI waits for approval on pull requests of new contributors. Until then
# only bots report, all green, so the suite must be seen to have passed. CTIT
# builds on Linux, so failures on other platforms do not matter.
REQUIRED_SUITE = "Build and Test Linux"


class Ineligible(Exception):
    """A pull request is not a bugfix CTIT can test; the message says why."""


def is_excluded(path: str) -> bool:
    """Whether a path never reaches the clang-tidy binary CTIT builds."""
    return "/test/" in path or "/unittests/" in path or path.endswith((".rst", ".md"))


def changed_checks(files: list[PullFile], resolve: Resolver) -> set[CheckName]:
    """Return the checks a pull request changes, rejecting wider changes."""
    checks: set[CheckName] = set()
    for entry in files:
        path: str = entry["filename"]
        if is_excluded(path):
            continue
        owners: set[CheckName] = (
            resolve(path) if entry.get("status") == "modified" else set()
        )
        if not owners:
            raise Ineligible(f"changes {path}, not the source of an existing check")
        checks |= owners
    if not checks:
        raise Ineligible("changes no check source")
    return checks


def ci_problem(check_runs: list[CheckRun]) -> str | None:
    """Return why LLVM's CI does not count as passed, or None if it does."""
    for run in check_runs:
        if run["name"] != REQUIRED_SUITE:
            continue
        if run.get("status") != "completed":
            return f"LLVM CI still running: {REQUIRED_SUITE}"
        if run.get("conclusion") != "success":
            return f"LLVM CI failed: {REQUIRED_SUITE}"
        return None
    return f"LLVM CI has not run {REQUIRED_SUITE}"

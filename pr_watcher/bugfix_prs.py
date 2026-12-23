"""Find llvm-project pull requests that only fix existing clang-tidy checks."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, TypeAlias

from pr_watcher.github_api import GitHubClient

LINUX_CI_RUN = "Build and Test Linux"

CheckName: TypeAlias = str
PullFile: TypeAlias = dict[str, Any]  # one entry of GET /pulls/{n}/files
Resolver: TypeAlias = Callable[[str], set[CheckName]]


def _is_docs_or_test(path: str) -> bool:
    return "/test/" in path or "/unittests/" in path or path.endswith((".rst", ".md"))


def fixed_checks(files: list[PullFile], resolve: Resolver) -> set[CheckName]:
    """Return an empty set if the PR also changes other code."""
    checks: set[CheckName] = set()
    for entry in files:
        path: str = entry["filename"]
        if _is_docs_or_test(path):
            continue
        file_checks: set[CheckName] = resolve(path)
        if entry["status"] != "modified" or not file_checks:
            return set()
        checks |= file_checks
    return checks


def bugfix_skip_reason(
    client: GitHubClient, repo: str, pull: dict[str, Any]
) -> str | None:
    branch: str = pull["base"]["ref"]
    if branch != "main":
        return f"targets {branch}"
    runs: list[dict[str, Any]] = client.paginate(
        f"repos/{repo}/commits/{pull['head']['sha']}/check-runs",
        items_key="check_runs",
    )
    for run in runs:
        if run["name"] == LINUX_CI_RUN and run["conclusion"] == "success":
            return None
    return f"{LINUX_CI_RUN} has not passed"

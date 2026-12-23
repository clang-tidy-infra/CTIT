"""Hide the comments of earlier runs when a run starts on an issue."""

from __future__ import annotations

import os
import re
from typing import Any

from pr_watcher.github_api import GitHubClient

# The trigger rule of check-tester.yaml: a line that starts with /redo.
REDO = re.compile(r"^\s*/redo(\s|$)", re.MULTILINE)

_COMMENTS = """
query($owner: String!, $name: String!, $number: Int!, $after: String) {
  repository(owner: $owner, name: $name) {
    issue(number: $number) {
      comments(first: 100, after: $after) {
        nodes { id databaseId isMinimized author { login } body }
        pageInfo { hasNextPage endCursor }
      }
    }
  }
}
"""

_HIDE = """
mutation($id: ID!) {
  minimizeComment(input: {subjectId: $id, classifier: OUTDATED}) {
    clientMutationId
  }
}
"""


def issue_comments(
    client: GitHubClient, repo: str, number: int
) -> list[dict[str, Any]]:
    owner, name = repo.split("/")
    comments: list[dict[str, Any]] = []
    after: str | None = None
    while True:
        variables = {"owner": owner, "name": name, "number": number, "after": after}
        page = client.graphql(_COMMENTS, variables)["repository"]["issue"]["comments"]
        comments.extend(page["nodes"])
        if not page["pageInfo"]["hasNextPage"]:
            return comments
        after = page["pageInfo"]["endCursor"]


def _author(comment: dict[str, Any]) -> str | None:
    # A deleted account has no author.
    return (comment.get("author") or {}).get("login")


def earlier_runs(
    comments: list[dict[str, Any]], run_comment: int, trigger: int | None
) -> list[str]:
    """Return the IDs of the comments that earlier runs left on the issue.

    Those are what CTIT posted before this run's comment, including failures
    and access notices, and the /redo commands that requested earlier runs.
    """
    bots = {_author(c) for c in comments if c["databaseId"] == run_comment}
    return [
        comment["id"]
        for comment in comments
        # Comment IDs grow over time.
        if comment["databaseId"] < run_comment
        and comment["databaseId"] != trigger
        and not comment["isMinimized"]
        and (_author(comment) in bots or REDO.search(comment["body"]))
    ]


def hide_earlier_runs(
    client: GitHubClient,
    repo: str,
    number: int,
    run_comment: int,
    trigger: int | None = None,
) -> int:
    """Hide what earlier runs left on the issue and return how many comments."""
    comments = issue_comments(client, repo, number)
    hidden = earlier_runs(comments, run_comment, trigger)
    for comment_id in hidden:
        client.graphql(_HIDE, {"id": comment_id})
    return len(hidden)


def main() -> None:
    trigger = os.environ.get("COMMENT_ID")
    count = hide_earlier_runs(
        GitHubClient(os.environ["GITHUB_TOKEN"]),
        os.environ["REPO"],
        int(os.environ["ISSUE_NUMBER"]),
        int(os.environ["REPORT_COMMENT_ID"]),
        int(trigger) if trigger else None,
    )
    print(f"Hid {count} comments of earlier runs")


if __name__ == "__main__":
    main()

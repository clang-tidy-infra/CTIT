import os
import unittest
from unittest.mock import MagicMock, patch

from testers.hide_earlier_runs import earlier_runs, issue_comments, main

BOT = "github-actions"


def _comment(database_id, author, body, minimized=False):
    return {
        "id": f"IC_{database_id}",
        "databaseId": database_id,
        "isMinimized": minimized,
        "author": {"login": author} if author else None,
        "body": body,
    }


# Modeled on issue #187: results, failures and /redo comments of earlier runs.
COMMENTS = [
    _comment(1, BOT, "### Clang-Tidy Integration Test Results"),
    _comment(2, "dev", "/redo"),
    _comment(3, BOT, "Run failed: https://github.com/o/r/actions/runs/1 (cc @dev)"),
    _comment(4, "outsider", "/redo"),
    _comment(5, BOT, "CTIT could not confirm that @outsider has commit access"),
    _comment(6, "dev", "The crash is in the second file, see the log."),
    _comment(7, "nightly", "<!-- ctit-nightly sha=abc -->\n\n/redo\n\nNew commits"),
    _comment(8, BOT, "<!-- ctit-run sha=abc -->\n\n### Results", minimized=True),
    _comment(9, None, "/redo"),
    _comment(10, "dev", "please /redo later"),
    _comment(11, "dev", "/redo"),
    _comment(12, BOT, "<!-- ctit-run -->\n\nRun started: https://x"),
    _comment(13, "dev", "/redo"),
]


class TestEarlierRuns(unittest.TestCase):
    def test_hides_runs_and_their_requests_but_not_discussion(self):
        self.assertEqual(
            earlier_runs(COMMENTS, run_comment=12, trigger=11),
            ["IC_1", "IC_2", "IC_3", "IC_4", "IC_5", "IC_7", "IC_9"],
        )

    def test_label_trigger_hides_every_earlier_request(self):
        self.assertIn("IC_11", earlier_runs(COMMENTS, run_comment=12, trigger=None))

    def test_bot_is_the_author_of_this_run_comment(self):
        comments = [
            _comment(1, "github-actions", "Run failed"),
            _comment(2, "ctit-app", "Run failed"),
            _comment(3, "ctit-app", "Run started"),
        ]
        self.assertEqual(earlier_runs(comments, run_comment=3, trigger=None), ["IC_2"])


class TestMain(unittest.TestCase):
    def test_reads_every_page_and_hides_earlier_runs(self):
        def page(nodes, cursor):
            return {
                "repository": {
                    "issue": {
                        "comments": {
                            "nodes": nodes,
                            "pageInfo": {
                                "hasNextPage": cursor is not None,
                                "endCursor": cursor,
                            },
                        }
                    }
                }
            }

        client = MagicMock()
        client.graphql.side_effect = [
            page(COMMENTS[:6], "next"),
            page(COMMENTS[6:], None),
            None,
            None,
        ]
        env = {
            "GITHUB_TOKEN": "token",
            "REPO": "o/r",
            "ISSUE_NUMBER": "187",
            "REPORT_COMMENT_ID": "12",
            "COMMENT_ID": "",
        }
        with (
            patch.dict(os.environ, env),
            patch("testers.hide_earlier_runs.GitHubClient", return_value=client),
            patch("testers.hide_earlier_runs.earlier_runs", return_value=["a", "b"]),
            patch("builtins.print"),
        ):
            main()
        listing = [c.args[1] for c in client.graphql.call_args_list[:2]]
        self.assertEqual(
            listing,
            [
                {"owner": "o", "name": "r", "number": 187, "after": None},
                {"owner": "o", "name": "r", "number": 187, "after": "next"},
            ],
        )
        hidden = [c.args[1] for c in client.graphql.call_args_list[2:]]
        self.assertEqual(hidden, [{"id": "a"}, {"id": "b"}])

    def test_issue_comments_stops_on_the_last_page(self):
        client = MagicMock()
        client.graphql.return_value = {
            "repository": {
                "issue": {
                    "comments": {
                        "nodes": COMMENTS,
                        "pageInfo": {"hasNextPage": False, "endCursor": None},
                    }
                }
            }
        }
        self.assertEqual(issue_comments(client, "o/r", 1), COMMENTS)
        client.graphql.assert_called_once()


if __name__ == "__main__":
    unittest.main()

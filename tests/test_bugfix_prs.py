import unittest

from pr_watcher.bugfix_prs import bugfix_skip_reason, fixed_checks

TIDY = "clang-tools-extra/clang-tidy"
INCLUDE_CLEANER = f"{TIDY}/misc/IncludeCleanerCheck.cpp"
ARGUMENT_COMMENT = f"{TIDY}/bugprone/ArgumentCommentCheck.cpp"

CHECKS = {
    INCLUDE_CLEANER: {"misc-include-cleaner"},
    ARGUMENT_COMMENT: {"bugprone-argument-comment"},
}


def resolve(path):
    return CHECKS.get(path, set())


def pull_file(filename, status="modified"):
    return {"filename": filename, "status": status}


def check_run(name, conclusion):
    return {"name": name, "conclusion": conclusion}


class TestFixedChecks(unittest.TestCase):
    def test_ignores_docs_and_tests(self):
        files = [
            pull_file(INCLUDE_CLEANER),
            pull_file("clang-tools-extra/docs/ReleaseNotes.md"),
            pull_file("clang-tools-extra/docs/clang-tidy/checks/list.rst"),
            pull_file("clang-tools-extra/test/clang-tidy/checkers/misc/foo.cpp"),
            pull_file("clang-tools-extra/unittests/clang-tidy/IncludeCleanerTest.cpp"),
        ]
        self.assertEqual(fixed_checks(files, resolve), {"misc-include-cleaner"})

    def test_several_checks(self):
        files = [pull_file(INCLUDE_CLEANER), pull_file(ARGUMENT_COMMENT)]
        self.assertEqual(
            fixed_checks(files, resolve),
            {"misc-include-cleaner", "bugprone-argument-comment"},
        )

    def test_other_code_changed(self):
        for path in (
            f"{TIDY}/utils/ExceptionAnalyzer.cpp",
            f"{TIDY}/misc/CMakeLists.txt",
            "clang/lib/AST/ParentMapContext.cpp",
        ):
            files = [pull_file(INCLUDE_CLEANER), pull_file(path)]
            self.assertEqual(fixed_checks(files, resolve), set(), path)

    def test_check_file_not_modified(self):
        for status in ("added", "removed", "renamed"):
            files = [pull_file(INCLUDE_CLEANER, status)]
            self.assertEqual(fixed_checks(files, resolve), set(), status)

    def test_only_docs_changed(self):
        files = [pull_file("clang-tools-extra/docs/ReleaseNotes.md")]
        self.assertEqual(fixed_checks(files, resolve), set())


class FakeClient:
    def __init__(self, check_runs):
        self.check_runs = check_runs

    def paginate(self, path, params=None, items_key=None):
        return self.check_runs


class TestBugfixSkipReason(unittest.TestCase):
    def _reason(self, check_runs, branch="main"):
        pull = {"base": {"ref": branch}, "head": {"sha": "abc"}}
        return bugfix_skip_reason(FakeClient(check_runs), "llvm/llvm-project", pull)

    def test_linux_ci_passed(self):
        runs = [
            check_run("Build and Test Linux", "success"),
            check_run("Build and Test macOS arm64", "failure"),
        ]
        self.assertIsNone(self._reason(runs))

    def test_linux_ci_not_passed(self):
        # A run in progress has no conclusion yet.
        for conclusion in ("failure", "cancelled", "skipped", None):
            runs = [check_run("Build and Test Linux", conclusion)]
            self.assertIn("has not passed", self._reason(runs), conclusion)

    def test_linux_ci_not_started(self):
        # CI of new contributors waits for approval, only bots run before that.
        runs = [check_run("automate-prs-labels", "success")]
        self.assertIn("has not passed", self._reason(runs))

    def test_release_branch(self):
        runs = [check_run("Build and Test Linux", "success")]
        self.assertEqual(self._reason(runs, "release/23.x"), "targets release/23.x")


if __name__ == "__main__":
    unittest.main()

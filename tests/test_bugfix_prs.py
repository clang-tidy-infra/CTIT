import unittest

from pr_watcher.bugfix_prs import Ineligible, changed_checks, ci_problem, is_excluded

TIDY = "clang-tools-extra/clang-tidy"

OWNERS = {
    f"{TIDY}/misc/IncludeCleanerCheck.cpp": {"misc-include-cleaner"},
    f"{TIDY}/bugprone/ArgumentCommentCheck.cpp": {"bugprone-argument-comment"},
    f"{TIDY}/bugprone/ArgumentCommentCheck.h": {"bugprone-argument-comment"},
}


def resolve(path):
    return OWNERS.get(path, set())


def pull_file(filename, status="modified"):
    return {"filename": filename, "status": status}


def check_run(name, conclusion="success", status="completed"):
    return {"name": name, "status": status, "conclusion": conclusion}


# What llvm/llvm-project#237775 reports while its CI waits for approval: only
# bots ran, and all of them are green.
AWAITING_APPROVAL = [
    check_run("Graphite / mergeability_check"),
    check_run("greeter", "skipped"),
    check_run("automate-prs-labels"),
]
PASSED_CI = [
    *AWAITING_APPROVAL,
    check_run("Compute Projects"),
    check_run("Build and Test Linux"),
    check_run("Build and Test Windows"),
    check_run("Build and Test macOS arm64"),
]


class TestIsExcluded(unittest.TestCase):
    def test_paths_that_never_reach_the_binary(self):
        for path in (
            "clang-tools-extra/docs/ReleaseNotes.md",
            "clang-tools-extra/docs/clang-tidy/checks/list.rst",
            "clang-tools-extra/test/clang-tidy/checkers/misc/foo.cpp",
            "clang-tools-extra/unittests/clang-tidy/IncludeCleanerTest.cpp",
        ):
            self.assertTrue(is_excluded(path), path)

    def test_check_source_is_kept(self):
        self.assertFalse(is_excluded(f"{TIDY}/misc/IncludeCleanerCheck.cpp"))


class TestChangedChecks(unittest.TestCase):
    def test_ignores_docs_and_tests_around_a_check_fix(self):
        # The files of llvm/llvm-project#237924.
        files = [
            pull_file(f"{TIDY}/misc/IncludeCleanerCheck.cpp"),
            pull_file("clang-tools-extra/docs/ReleaseNotes.md"),
            pull_file("clang-tools-extra/unittests/clang-tidy/IncludeCleanerTest.cpp"),
        ]
        self.assertEqual(changed_checks(files, resolve), {"misc-include-cleaner"})

    def test_header_and_source_are_one_check(self):
        files = [
            pull_file(f"{TIDY}/bugprone/ArgumentCommentCheck.cpp"),
            pull_file(f"{TIDY}/bugprone/ArgumentCommentCheck.h"),
        ]
        self.assertEqual(changed_checks(files, resolve), {"bugprone-argument-comment"})

    def test_collects_every_check_of_a_pull_request(self):
        files = [
            pull_file(f"{TIDY}/misc/IncludeCleanerCheck.cpp"),
            pull_file(f"{TIDY}/bugprone/ArgumentCommentCheck.cpp"),
        ]
        self.assertEqual(
            changed_checks(files, resolve),
            {"misc-include-cleaner", "bugprone-argument-comment"},
        )

    def test_rejects_wider_changes(self):
        for path in (
            f"{TIDY}/utils/ExceptionAnalyzer.cpp",
            f"{TIDY}/ClangTidy.cpp",
            f"{TIDY}/cert/CERTTidyModule.cpp",
            f"{TIDY}/misc/CMakeLists.txt",
            "clang/lib/AST/ParentMapContext.cpp",
        ):
            files = [pull_file(f"{TIDY}/misc/IncludeCleanerCheck.cpp"), pull_file(path)]
            with self.assertRaisesRegex(Ineligible, path):
                changed_checks(files, resolve)

    def test_rejects_a_check_source_that_is_not_just_modified(self):
        path = f"{TIDY}/misc/IncludeCleanerCheck.cpp"
        for status in ("added", "removed", "renamed"):
            with self.assertRaises(Ineligible):
                changed_checks([pull_file(path, status)], resolve)

    def test_rejects_pull_requests_without_check_sources(self):
        files = [pull_file("clang-tools-extra/docs/clang-tidy/checks/misc/foo.md")]
        with self.assertRaisesRegex(Ineligible, "no check source"):
            changed_checks(files, resolve)


class TestCiProblem(unittest.TestCase):
    def test_passed(self):
        self.assertIsNone(ci_problem(PASSED_CI))

    def test_green_bots_do_not_count_as_a_passed_ci(self):
        self.assertIn("has not run", ci_problem(AWAITING_APPROVAL))

    def test_no_check_runs_at_all(self):
        self.assertIn("has not run", ci_problem([]))

    def test_failed_linux_suite(self):
        runs = [check_run("Build and Test Linux", "failure")]
        self.assertIn("failed: Build and Test Linux", ci_problem(runs))

    def test_cancelled_linux_suite_is_not_a_pass(self):
        runs = [check_run("Build and Test Linux", "cancelled")]
        self.assertIn("failed", ci_problem(runs))

    def test_skipped_linux_suite_is_not_a_pass(self):
        runs = [check_run("Build and Test Linux", "skipped")]
        self.assertIn("failed", ci_problem(runs))

    def test_running_linux_suite(self):
        runs = [check_run("Build and Test Linux", None, "in_progress")]
        self.assertIn("still running", ci_problem(runs))

    def test_other_platforms_do_not_matter(self):
        # CTIT builds on Linux; llvm/llvm-project#247637 only failed on macOS.
        runs = [
            check_run("Build and Test Linux"),
            check_run("Build and Test macOS arm64", "failure"),
            check_run("Build and Test Windows", None, "in_progress"),
            check_run("code_formatter", "failure"),
        ]
        self.assertIsNone(ci_problem(runs))


if __name__ == "__main__":
    unittest.main()

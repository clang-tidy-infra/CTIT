import contextlib
import io
import unittest

from pr_watcher.find_new_check_prs import (
    SEARCH_FILTERS,
    added_check_classes,
    added_patch_blocks,
    check_language,
    collect_targets,
    new_check_names,
    search_recent_prs,
)
from tests.test_analyzer_checkers import (
    FSETPOS_DOCS_PATCH,
    FSETPOS_TD_PATCH,
    pull_files,
)
from tests.test_bugfix_prs import INCLUDE_CLEANER, check_run, pull_file, resolve
from tests.test_clang_diagnostics import FENV, GROUP, PURE, diagnostic_files

TIDY_ROOT = "clang-tools-extra/clang-tidy"
DOCS_ROOT = "clang-tools-extra/docs/clang-tidy/checks"
TESTS_ROOT = "clang-tools-extra/test/clang-tidy/checkers"

BUGPRONE_MODULE_PATCH = """@@ -14,6 +14,7 @@
 #include "SizeofExpressionCheck.h"
+#include "SmartPtrInitializationCheck.h"
 #include "StringConstructorCheck.h"
@@ -50,6 +51,8 @@ class BugproneModule : public ClangTidyModule {
     CheckFactories.registerCheck<SizeofExpressionCheck>(
         "bugprone-sizeof-expression");
+    CheckFactories.registerCheck<SmartPtrInitializationCheck>(
+        "bugprone-smart-ptr-initialization");
     CheckFactories.registerCheck<StringConstructorCheck>(
"""

CERT_MODULE_PATCH = """@@ -30,6 +30,8 @@ class CERTModule : public ClangTidyModule {
+    CheckFactories.registerCheck<bugprone::SmartPtrInitializationCheck>(
+        "cert-mem56-cpp");
"""


REFLOWED_READABILITY_PATCH = """@@ -10,6 +10,7 @@
+#include "RedundantTagCheck.h"
@@ -40,8 +41,12 @@ class ReadabilityModule : public ClangTidyModule {
-    CheckFactories.registerCheck<NonConstParameterCheck>("readability-non-const-parameter");
+    CheckFactories.registerCheck<NonConstParameterCheck>(
+        "readability-non-const-parameter");
+    CheckFactories.registerCheck<RedundantTagCheck>(
+        "readability-redundant-tag");
"""


def _new_check_pr_files():
    """Mirrors llvm/llvm-project#181570: a new check plus a cert alias."""
    return [
        {
            "filename": f"{TIDY_ROOT}/bugprone/BugproneTidyModule.cpp",
            "status": "modified",
            "patch": BUGPRONE_MODULE_PATCH,
        },
        {
            "filename": f"{TIDY_ROOT}/bugprone/SmartPtrInitializationCheck.h",
            "status": "added",
        },
        {
            "filename": f"{TIDY_ROOT}/bugprone/SmartPtrInitializationCheck.cpp",
            "status": "added",
        },
        {
            "filename": f"{TIDY_ROOT}/cert/CERTTidyModule.cpp",
            "status": "modified",
            "patch": CERT_MODULE_PATCH,
        },
        {
            "filename": f"{DOCS_ROOT}/bugprone/smart-ptr-initialization.md",
            "status": "added",
        },
        {"filename": f"{DOCS_ROOT}/cert/mem56-cpp.md", "status": "added"},
        {"filename": f"{DOCS_ROOT}/list.md", "status": "modified"},
        {
            "filename": f"{TESTS_ROOT}/bugprone/smart-ptr-initialization.cpp",
            "status": "added",
        },
    ]


class TestAddedPatchBlocks(unittest.TestCase):
    def test_splits_runs_of_added_lines(self):
        blocks = added_patch_blocks(BUGPRONE_MODULE_PATCH)
        self.assertEqual(len(blocks), 2)
        self.assertEqual(blocks[0], '#include "SmartPtrInitializationCheck.h"')
        self.assertIn("bugprone-smart-ptr-initialization", blocks[1])

    def test_ignores_context_and_removed_lines(self):
        patch = "@@ -1,2 +1,2 @@\n-old line\n context\n+new line\n"
        self.assertEqual(added_patch_blocks(patch), ["new line"])

    def test_ignores_file_header(self):
        patch = "--- a/file\n+++ b/file\n@@ -0,0 +1 @@\n+added\n"
        self.assertEqual(added_patch_blocks(patch), ["added"])

    def test_keeps_added_code_that_itself_starts_with_plus(self):
        patch = "@@ -1,2 +1,3 @@\n context\n+++counter;\n+registerCheck<X>();\n"
        self.assertEqual(added_patch_blocks(patch), ["++counter;\nregisterCheck<X>();"])

    def test_separates_blocks_across_hunks(self):
        patch = "@@ -1 +1 @@\n+first\n@@ -9 +9 @@\n+second\n"
        self.assertEqual(added_patch_blocks(patch), ["first", "second"])


class TestNewCheckNames(unittest.TestCase):
    def test_reports_new_check_and_drops_alias(self):
        self.assertEqual(
            new_check_names(_new_check_pr_files()),
            {"bugprone-smart-ptr-initialization"},
        )

    def test_ignores_pull_request_without_new_check_file(self):
        files = [
            {
                "filename": f"{TIDY_ROOT}/bugprone/SizeofExpressionCheck.cpp",
                "status": "modified",
                "patch": "@@ -1,1 +1,1 @@\n+// fix\n",
            }
        ]
        self.assertEqual(new_check_names(files), set())

    def test_ignores_registrations_only_touched_by_clang_format(self):
        """llvm/llvm-project#210007 reflowed ten neighbouring registrations."""
        files = [
            {
                "filename": f"{TIDY_ROOT}/readability/ReadabilityTidyModule.cpp",
                "status": "modified",
                "patch": REFLOWED_READABILITY_PATCH,
            },
            {
                "filename": f"{TIDY_ROOT}/readability/RedundantTagCheck.h",
                "status": "added",
            },
        ]
        self.assertEqual(new_check_names(files), {"readability-redundant-tag"})

    def test_falls_back_to_docs_when_patch_is_missing(self):
        files = [
            {
                "filename": f"{TIDY_ROOT}/performance/PerformanceTidyModule.cpp",
                "status": "modified",
            },
            {
                "filename": f"{TIDY_ROOT}/performance/InefficientSubstrCheck.h",
                "status": "added",
            },
            {
                "filename": f"{DOCS_ROOT}/performance/inefficient-substr.rst",
                "status": "added",
            },
            {"filename": f"{DOCS_ROOT}/cert/oop11-cpp.rst", "status": "added"},
        ]
        self.assertEqual(new_check_names(files), {"performance-inefficient-substr"})


class TestAddedCheckClasses(unittest.TestCase):
    def test_collects_headers_and_sources(self):
        files = [
            {
                "filename": f"{TIDY_ROOT}/bugprone/SmartPtrInitializationCheck.cpp",
                "status": "added",
            },
            {
                "filename": f"{TIDY_ROOT}/bugprone/SizeofExpressionCheck.cpp",
                "status": "modified",
            },
        ]
        self.assertEqual(
            added_check_classes(files),
            {("bugprone", "SmartPtrInitializationCheck")},
        )


class TestCheckLanguage(unittest.TestCase):
    def test_uses_c_when_every_new_test_is_c(self):
        files = [
            {
                "filename": f"{TESTS_ROOT}/bugprone/custom-errno-declaration.c",
                "status": "added",
            }
        ]
        language = check_language(files, "bugprone-custom-errno-declaration")
        self.assertEqual(language, "c")

    def test_uses_cpp_when_any_new_test_is_cpp(self):
        files = [
            {
                "filename": f"{TESTS_ROOT}/misc/redundant-expression.c",
                "status": "added",
            },
            {
                "filename": f"{TESTS_ROOT}/misc/redundant-expression-cxx17.cpp",
                "status": "added",
            },
        ]
        self.assertEqual(check_language(files, "misc-redundant-expression"), "cpp")

    def test_defaults_to_cpp_without_tests(self):
        self.assertEqual(check_language([], "modernize-use-bit-cast"), "cpp")

    def test_ignores_tests_of_another_check(self):
        files = [
            {"filename": f"{TESTS_ROOT}/bugprone/other-check.c", "status": "added"}
        ]
        self.assertEqual(check_language(files, "bugprone-smart-ptr"), "cpp")


class FakeSearchClient:
    def __init__(self, pages):
        self.pages = list(pages)
        self.queries = []

    def paginate(self, path, params=None, items_key=None):
        self.queries.append((params or {}).get("q", ""))
        return self.pages.pop(0) if self.pages else []


class TestSearchRecentPrs(unittest.TestCase):
    def test_unions_filters_and_sorts_by_activity(self):
        client = FakeSearchClient(
            [
                [{"number": 1, "updated_at": "2026-09-13T00:00:00Z", "draft": False}],
                [
                    {"number": 1, "updated_at": "2026-09-13T00:00:00Z", "draft": False},
                    {"number": 2, "updated_at": "2026-09-13T10:00:00Z", "draft": False},
                ],
            ]
        )
        prs = search_recent_prs(
            client, "llvm/llvm-project", "2026-09-12T00:00:00Z", False
        )
        self.assertEqual([pull["number"] for pull in prs], [2, 1])
        self.assertEqual(len(client.queries), len(SEARCH_FILTERS))
        self.assertTrue(any('label:"clang:frontend"' in q for q in client.queries))
        for query in client.queries:
            self.assertIn("repo:llvm/llvm-project is:pr is:open", query)
            self.assertIn("updated:>=2026-09-12T00:00:00Z", query)

    def test_drops_drafts_unless_requested(self):
        pages = [
            [{"number": 3, "updated_at": "2026-09-13T00:00:00Z", "draft": True}],
        ]
        self.assertEqual(
            search_recent_prs(FakeSearchClient(pages), "r", "since", False), []
        )
        self.assertEqual(
            len(search_recent_prs(FakeSearchClient(list(pages)), "r", "since", True)), 1
        )


class FakePullClient:
    """Serves one search hit per PR, its files, its head revision and its CI result."""

    def __init__(self, files_by_pr, linux_ci="success", mergeable_state="unknown"):
        self.files_by_pr = files_by_pr
        self.linux_ci = linux_ci
        self.mergeable_state = mergeable_state
        self.gets = []

    def paginate(self, path, params=None, items_key=None):
        if path == "search/issues":
            return [
                {"number": number, "title": f"PR {number}", "updated_at": "now"}
                for number in self.files_by_pr
            ]
        if path.endswith("/check-runs"):
            return [check_run("Build and Test Linux", self.linux_ci)]
        number = int(path.split("/")[-2])
        return self.files_by_pr[number]

    def get(self, path, params=None):
        self.gets.append(path)
        return {
            "head": {"sha": f"sha{path.split('/')[-1]}"},
            "base": {"ref": "main"},
            "mergeable_state": self.mergeable_state,
        }


BUGFIX_FILES = [
    pull_file(INCLUDE_CLEANER),
    pull_file(f"{TESTS_ROOT}/misc/include-cleaner.cpp"),
]


class TestCollectTargets(unittest.TestCase):
    def _collect(self, client, resolver=None):
        with contextlib.redirect_stdout(io.StringIO()) as output:
            targets = collect_targets(
                client, "llvm/llvm-project", "since", False, resolver
            )
        return targets, output.getvalue()

    def test_only_dirty_means_conflicts(self):
        for state in ("dirty", "unknown", "clean", "blocked", None):
            with self.subTest(state=state):
                client = FakePullClient(
                    {181570: _new_check_pr_files()}, mergeable_state=state
                )
                targets, _ = self._collect(client)
                self.assertEqual([t.has_conflicts for t in targets], [state == "dirty"])

    def test_keeps_dirty_bugfix_for_summary_even_without_passing_ci(self):
        client = FakePullClient(
            {237924: BUGFIX_FILES}, linux_ci="failure", mergeable_state="dirty"
        )
        targets, _ = self._collect(client, resolve)
        self.assertEqual([t.has_conflicts for t in targets], [True])

    def test_adds_analyzer_checker_target(self):
        client = FakePullClient(
            {234672: pull_files(FSETPOS_TD_PATCH, FSETPOS_DOCS_PATCH)}
        )
        targets, _ = self._collect(client)
        self.assertEqual(
            [(t.check_name, t.language, t.head_sha) for t in targets],
            [("clang-analyzer-unix.fsetpos", "c", "sha234672")],
        )

    def test_groups_clang_warnings_before_bugfixes_and_reads_each_head_once(self):
        client = FakePullClient(
            {
                237924: BUGFIX_FILES,
                217817: diagnostic_files(PURE, GROUP, "Sema/attr-const-pure.c"),
                199009: diagnostic_files(FENV),
            }
        )
        targets, _ = self._collect(client, resolve)
        self.assertEqual(
            [(t.check_name, t.language, t.head_sha, t.bugfix) for t in targets],
            [
                ("clang-diagnostic-invalid-pure-attribute", "c", "sha217817", False),
                ("clang-diagnostic-fenv-access", "cpp", "sha199009", False),
                ("misc-include-cleaner", "cpp", "sha237924", True),
            ],
        )
        self.assertEqual(len(client.gets), 3)

    def test_resolves_existing_warning_group_independently_of_bugfixes(self):
        files = diagnostic_files(
            PURE.replace("InvalidPureAttribute", "IgnoredAttributes")
        )
        client = FakePullClient({42: files})
        targets = collect_targets(
            client,
            "llvm/llvm-project",
            "since",
            False,
            diagnostic_groups={"IgnoredAttributes": "ignored-attributes"},
        )
        self.assertEqual(
            [(t.check_name, t.head_sha, t.bugfix) for t in targets],
            [("clang-diagnostic-ignored-attributes", "sha42", False)],
        )

    def test_logs_skipped_analyzer_checker(self):
        td_patch = '@@ -1 +1 @@\n+def NoDeleteChecker : Checker<"NoDeleteChecker">,\n'
        docs_patch = "@@ -1 +1 @@\n+#### alpha.webkit.NoDeleteChecker\n"
        client = FakePullClient({177839: pull_files(td_patch, docs_patch)})
        targets, output = self._collect(client)
        self.assertEqual(targets, [])
        self.assertEqual(client.gets, [])
        self.assertIn(
            "skipping alpha.webkit.NoDeleteChecker: the corpus has no webkit code",
            output,
        )

    def test_adds_bugfix_target(self):
        targets, _ = self._collect(FakePullClient({237924: BUGFIX_FILES}), resolve)
        self.assertEqual(
            [(t.check_name, t.bugfix, t.head_sha, t.language) for t in targets],
            [("misc-include-cleaner", True, "sha237924", "cpp")],
        )

    def test_ignores_bugfixes_by_default(self):
        targets, _ = self._collect(FakePullClient({237924: BUGFIX_FILES}))
        self.assertEqual(targets, [])

    def test_puts_bugfixes_after_new_checks(self):
        client = FakePullClient({237924: BUGFIX_FILES, 181570: _new_check_pr_files()})
        targets, _ = self._collect(client, resolve)
        self.assertEqual(
            [(t.pr_number, t.bugfix) for t in targets],
            [(181570, False), (237924, True)],
        )

    def test_skips_bugfix_without_passed_ci(self):
        client = FakePullClient({237924: BUGFIX_FILES}, linux_ci="failure")
        targets, output = self._collect(client, resolve)
        self.assertEqual(targets, [])
        self.assertIn("PR #237924: skipping bugfix: Build and Test Linux", output)


if __name__ == "__main__":
    unittest.main()

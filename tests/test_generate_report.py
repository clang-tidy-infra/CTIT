import io
import os
import tempfile
import unittest
from unittest.mock import patch

from crash_detection.detect_crashes import Crash
from testers.fixits import BrokenFix, FixitResult
from testers.generate_report import (
    MAX_ANALYZER_NOTES,
    MAX_CHECK_TIMES,
    MAX_CRASH_EXAMPLES,
    Issue,
    Note,
    ProjectResult,
    RESULTS_MARKER,
    diff_against_baseline,
    generate_markdown,
    generate_report,
    get_relative_path,
    parse_log_file,
    write_ai_report_template,
    write_baseline_comparison,
    write_check_times,
    write_project_details,
    write_summary_table,
    write_fixits,
)

STACK_DUMP = (
    "PLEASE submit a bug report to https://github.com/llvm/llvm-project/issues/\n"
    "Stack dump:\n"
    "0.\tProgram arguments: clang-tidy foo.cpp\n"
    "1.\t<eof> parser at end of file\n"
    "2.\tASTMatcher: Processing 'bugprone-smart-ptr-initialization' against:\n"
)


class TestProjectResultStatus(unittest.TestCase):
    def test_pass(self):
        r = ProjectResult(name="test")
        self.assertEqual(r.status_text, "Pass")

    def test_warnings(self):
        r = ProjectResult(name="test", warnings_count=3)
        self.assertEqual(r.status_text, "Warnings")

    def test_errors(self):
        r = ProjectResult(name="test", errors_count=1)
        self.assertEqual(r.status_text, "Fail")

    def test_crash(self):
        r = ProjectResult(name="test", has_crash=True)
        self.assertEqual(r.status_text, "CRASH")

    def test_crash_takes_priority_over_errors(self):
        r = ProjectResult(name="test", errors_count=5, has_crash=True)
        self.assertEqual(r.status_text, "CRASH")

    def test_errors_take_priority_over_warnings(self):
        r = ProjectResult(name="test", warnings_count=3, errors_count=1)
        self.assertEqual(r.status_text, "Fail")


class TestGetRelativePath(unittest.TestCase):
    def testtest_projects_dir_path(self):
        path = "/home/runner/test_projects/cppcheck/lib/token.cpp"
        self.assertEqual(get_relative_path(path, "cppcheck"), "lib/token.cpp")

    def testtest_projects_path(self):
        path = "/home/user/CTIT/test-projects/cppcheck/lib/token.cpp"
        self.assertEqual(get_relative_path(path, "cppcheck"), "lib/token.cpp")

    def test_project_name_path(self):
        path = "/home/user/poco/src/file.cpp"
        self.assertEqual(get_relative_path(path, "poco"), "src/file.cpp")

    def test_without_marker(self):
        path = "/some/other/path/file.cpp"
        self.assertEqual(get_relative_path(path, "unknown"), "file.cpp")

    def test_nested_path(self):
        path = "/root/_work/cppcheck/src/deep/nested/file.h"
        self.assertEqual(get_relative_path(path, "cppcheck"), "src/deep/nested/file.h")

    def testtest_projects_dir_takes_priority(self):
        path = "/root/test_projects/cppcheck/test-projects/cppcheck/file.cpp"
        self.assertEqual(
            get_relative_path(path, "cppcheck"),
            "test-projects/cppcheck/file.cpp",
        )


class TestParseLogFile(unittest.TestCase):
    def _write_log(self, tmp_dir, name, content):
        path = os.path.join(tmp_dir, f"{name}.log")
        with open(path, "w") as f:
            f.write(content)
        return path

    def test_empty_log(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            path = self._write_log(tmp_dir, "empty", "")
            result = parse_log_file(path)
            self.assertEqual(result.name, "empty")
            self.assertEqual(result.warnings_count, 0)
            self.assertEqual(result.errors_count, 0)
            self.assertFalse(result.has_crash)
            self.assertEqual(result.issues, [])
            self.assertIsNone(result.elapsed_seconds)

    def test_analysis_time_in_report(self):
        for seconds in (0.0, 123.456789):
            with (
                self.subTest(seconds=seconds),
                tempfile.TemporaryDirectory() as tmp_dir,
            ):
                path = self._write_log(
                    tmp_dir, "proj", f"CTIT analysis elapsed seconds: {seconds:.6f}\n"
                )
                result = parse_log_file(path)
                self.assertEqual(result.elapsed_seconds, seconds)
                self.assertEqual(result.issues, [])
                output = io.StringIO()
                write_summary_table(output, [result])
                self.assertIn("Full tidy time (s)", output.getvalue())
                self.assertIn(f"| {seconds:.2f} |", output.getvalue())

    def test_single_warning(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            log = "/path/_work/proj/src/file.cpp:10:5: warning: unused variable [bugprone-unused]\n"
            path = self._write_log(tmp_dir, "proj", log)
            result = parse_log_file(path)
            self.assertEqual(result.warnings_count, 1)
            self.assertEqual(result.errors_count, 0)
            self.assertEqual(len(result.issues), 1)
            self.assertEqual(result.issues[0].severity, "warning")
            self.assertEqual(result.issues[0].line, 10)
            self.assertEqual(result.issues[0].col, 5)
            self.assertEqual(result.issues[0].check_name, "bugprone-unused")

    def test_single_error(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            log = "/path/file.cpp:20:3: error: something bad [misc-error]\n"
            path = self._write_log(tmp_dir, "proj", log)
            result = parse_log_file(path)
            self.assertEqual(result.warnings_count, 0)
            self.assertEqual(result.errors_count, 1)
            self.assertEqual(result.issues[0].severity, "error")

    def test_multiple_issues(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            log = (
                "/path/a.cpp:1:1: warning: msg1 [check-a]\n"
                "/path/b.cpp:2:2: warning: msg2 [check-b]\n"
                "/path/c.cpp:3:3: error: something bad [check-c]\n"
            )
            path = self._write_log(tmp_dir, "proj", log)
            result = parse_log_file(path)
            self.assertEqual(result.warnings_count, 2)
            self.assertEqual(result.errors_count, 1)
            self.assertEqual(len(result.issues), 3)

    def test_crash_segfault(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            log = "Segmentation fault (core dumped)\n"
            path = self._write_log(tmp_dir, "proj", log)
            result = parse_log_file(path)
            self.assertTrue(result.has_crash)

    def test_crash_stack_dump(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            log = "Stack dump:\n0. some frame\n"
            path = self._write_log(tmp_dir, "proj", log)
            result = parse_log_file(path)
            self.assertTrue(result.has_crash)

    def test_crash_context_is_captured(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            path = self._write_log(tmp_dir, "proj", STACK_DUMP)
            result = parse_log_file(path)
            self.assertTrue(result.has_crash)
            self.assertEqual(len(result.crashes), 1)
            self.assertEqual(
                result.crashes[0].check, "bugprone-smart-ptr-initialization"
            )
            self.assertIn("Stack dump:\n", result.crashes[0].lines)

    def test_crash_without_stack_dump(self):
        for log in ("LLVM ERROR: out of memory\n", "Assertion `N' failed.\n"):
            with self.subTest(log=log), tempfile.TemporaryDirectory() as tmp_dir:
                path = self._write_log(tmp_dir, "proj", log)
                result = parse_log_file(path)
                self.assertTrue(result.has_crash)
                self.assertEqual(len(result.crashes), 1)

    def test_segfault_without_crash_context(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            path = self._write_log(
                tmp_dir, "proj", "Segmentation fault (core dumped)\n"
            )
            result = parse_log_file(path)
            self.assertTrue(result.has_crash)
            self.assertEqual(result.crashes, [])

    def test_context_extraction(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            log = (
                "/path/file.cpp:10:5: warning: bad code [check-a]\n" "    int x = 0;\n"
            )
            path = self._write_log(tmp_dir, "proj", log)
            result = parse_log_file(path)
            self.assertEqual(result.issues[0].context, "int x = 0;")

    def test_context_skips_paths(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            log = (
                "/path/file.cpp:10:5: warning: bad code [check-a]\n"
                "/another/path/file.cpp:20:3: warning: other [check-b]\n"
            )
            path = self._write_log(tmp_dir, "proj", log)
            result = parse_log_file(path)
            self.assertIsNone(result.issues[0].context)

    def test_nonexistent_file(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            path = os.path.join(tmp_dir, "nonexistent.log")
            result = parse_log_file(path)
            self.assertEqual(result.name, "nonexistent")
            self.assertEqual(result.warnings_count, 0)

    def test_noise_lines_ignored(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            log = (
                "Some random output\n"
                "clang-tidy is running...\n"
                "/path/file.cpp:10:5: warning: msg [check-a]\n"
                "More noise\n"
            )
            path = self._write_log(tmp_dir, "proj", log)
            result = parse_log_file(path)
            self.assertEqual(result.warnings_count, 1)
            self.assertEqual(len(result.issues), 1)

    def test_deduplicates_same_location_and_check(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            log = (
                "/path/proj/include/header.h:75:9: warning: use scoped_lock [modernize-use-scoped-lock]\n"
                "75 |         std::lock_guard<std::mutex> lock(m_);\n"
                "/path/proj/include/header.h:75:9: warning: use scoped_lock [modernize-use-scoped-lock]\n"
                "75 |         std::lock_guard<std::mutex> lock(m_);\n"
                "/path/proj/include/header.h:75:9: warning: use scoped_lock [modernize-use-scoped-lock]\n"
                "75 |         std::lock_guard<std::mutex> lock(m_);\n"
            )
            path = self._write_log(tmp_dir, "proj", log)
            result = parse_log_file(path)
            self.assertEqual(result.warnings_count, 1)
            self.assertEqual(len(result.issues), 1)

    def test_different_lines_not_deduplicated(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            log = (
                "/path/proj/header.h:10:5: warning: msg [check-a]\n"
                "/path/proj/header.h:20:5: warning: msg [check-a]\n"
            )
            path = self._write_log(tmp_dir, "proj", log)
            result = parse_log_file(path)
            self.assertEqual(result.warnings_count, 2)
            self.assertEqual(len(result.issues), 2)

    def test_different_columns_not_deduplicated(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            log = (
                "/path/proj/header.h:10:5: warning: msg [check-a]\n"
                "/path/proj/header.h:10:9: warning: msg [check-a]\n"
            )
            path = self._write_log(tmp_dir, "proj", log)
            result = parse_log_file(path)
            self.assertEqual(result.warnings_count, 2)
            self.assertEqual(len(result.issues), 2)

    def test_different_checks_same_location_not_deduplicated(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            log = (
                "/path/proj/file.cpp:10:5: warning: msg1 [check-a]\n"
                "/path/proj/file.cpp:10:5: warning: msg2 [check-b]\n"
            )
            path = self._write_log(tmp_dir, "proj", log)
            result = parse_log_file(path)
            self.assertEqual(result.warnings_count, 2)
            self.assertEqual(len(result.issues), 2)

    def test_different_files_same_line_not_deduplicated(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            log = (
                "/path/proj/a.h:10:5: warning: msg [check-a]\n"
                "/path/proj/b.h:10:5: warning: msg [check-a]\n"
            )
            path = self._write_log(tmp_dir, "proj", log)
            result = parse_log_file(path)
            self.assertEqual(result.warnings_count, 2)
            self.assertEqual(len(result.issues), 2)

    def test_dedup_keeps_first_occurrence_context(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            log = (
                "/path/proj/header.h:10:5: warning: msg [check-a]\n"
                "10 |     int x = 0;\n"
                "/path/proj/header.h:10:5: warning: msg [check-a]\n"
                "10 |     int x = 0;\n"
            )
            path = self._write_log(tmp_dir, "proj", log)
            result = parse_log_file(path)
            self.assertEqual(len(result.issues), 1)
            self.assertEqual(result.issues[0].context, "10 |     int x = 0;")

    def test_dedup_mixed_warning_and_error_same_location(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            log = (
                "/path/proj/file.cpp:10:5: warning: msg [check-a]\n"
                "/path/proj/file.cpp:10:5: error: msg [check-a]\n"
            )
            path = self._write_log(tmp_dir, "proj", log)
            result = parse_log_file(path)
            # Same file, line, column, and check: the first one wins.
            self.assertEqual(len(result.issues), 1)
            self.assertEqual(result.issues[0].severity, "warning")


class TestWriteSummaryTable(unittest.TestCase):
    def test_single_project_pass(self):
        f = io.StringIO()
        results = [ProjectResult(name="proj")]
        write_summary_table(f, results)
        output = f.getvalue()
        self.assertIn("| **proj** |", output)
        self.assertIn("| 0 | 0 | - |", output)
        self.assertIn("| — |", output)

    def test_project_with_crash(self):
        f = io.StringIO()
        results = [ProjectResult(name="proj", has_crash=True)]
        write_summary_table(f, results)
        output = f.getvalue()
        self.assertIn("YES", output)

    def test_multiple_projects(self):
        f = io.StringIO()
        results = [
            ProjectResult(name="a", warnings_count=2),
            ProjectResult(name="b", errors_count=1),
        ]
        write_summary_table(f, results)
        output = f.getvalue()
        self.assertIn("| **a** |", output)
        self.assertIn("| **b** |", output)

    def test_header_present(self):
        f = io.StringIO()
        write_summary_table(f, [])
        self.assertIn("| Project | Status |", f.getvalue())


LIFETIME_LOG = (
    "/w/test_projects/proj/src/a.cpp:10:5: warning: object whose reference is "
    "captured does not live long enough "
    "[clang-diagnostic-lifetime-safety-use-after-scope]\n"
    "   10 |   v = s;\n"
    "      |   ^\n"
    "/w/test_projects/proj/src/a.cpp:11:3: note: destroyed here\n"
    "   11 |   }\n"
    "      |   ^\n"
    "/usr/include/c++/string_view:20:1: note: expanded from macro 'X'\n"
    "/w/test_projects/proj/src/a.cpp:12:8: note: later used here\n"
    "/w/test_projects/proj/src/b.cpp:3:1: warning: an exception may be thrown "
    "in function 'f' which should not throw exceptions [bugprone-exception-escape]\n"
    "/w/test_projects/proj/src/b.cpp:5:3: note: frame #0: unhandled exception of "
    "type 'int' may be thrown in function 'f' here\n"
)


class TestNotes(unittest.TestCase):
    def _parse(self, content):
        with tempfile.TemporaryDirectory() as tmp_dir:
            path = os.path.join(tmp_dir, "proj.log")
            with open(path, "w") as f:
                f.write(content)
            return parse_log_file(path)

    def test_collects_lifetime_safety_path(self):
        result = self._parse(LIFETIME_LOG)
        notes = result.issues[0].notes
        self.assertEqual(
            [(n.file_path, n.line, n.in_project) for n in notes],
            [
                ("src/a.cpp", 11, True),
                ("/usr/include/c++/string_view", 20, False),
                ("src/a.cpp", 12, True),
            ],
        )
        self.assertEqual(notes[0].message, "destroyed here")

    def test_collects_notes_of_any_check(self):
        result = self._parse(LIFETIME_LOG)
        self.assertEqual(result.issues[1].check_name, "bugprone-exception-escape")
        self.assertEqual(
            [(n.file_path, n.line) for n in result.issues[1].notes], [("src/b.cpp", 5)]
        )

    def test_notes_before_any_warning_are_ignored(self):
        result = self._parse("/w/test_projects/proj/a.cpp:1:1: note: stray\n")
        self.assertEqual(result.issues, [])

    def test_unlocated_diagnostic_ends_previous_notes(self):
        for severity in ("warning", "error", "fatal error"):
            with self.subTest(severity=severity):
                result = self._parse(
                    "/w/test_projects/proj/lib/pathmatch.h:285:30: warning: "
                    "implicit this should be marked lifetimebound [clang-diagnostic-test]\n"
                    "/w/test_projects/proj/lib/pathmatch.h:287:16: note: param returned here\n"
                    f"{severity}: diagnostic without a location [clang-diagnostic-test]\n"
                    "/w/test_projects/proj/test/testvaarg.cpp:363:1: note: param returned here\n"
                    "/w/test_projects/proj/test/fixture.h:344:229: note: expanded from macro\n"
                    "/w/test_projects/proj/src/next.cpp:10:5: warning: next [clang-diagnostic-test]\n"
                    "/w/test_projects/proj/src/next.cpp:12:8: note: later used here\n"
                )
                self.assertEqual(len(result.issues), 2)
                self.assertEqual(
                    [
                        [(n.file_path, n.line) for n in issue.notes]
                        for issue in result.issues
                    ],
                    [[("lib/pathmatch.h", 287)], [("src/next.cpp", 12)]],
                )

    def test_duplicate_warning_does_not_repeat_its_path(self):
        result = self._parse(LIFETIME_LOG + LIFETIME_LOG)
        self.assertEqual(len(result.issues), 2)
        self.assertEqual(len(result.issues[0].notes), 3)

    def test_renders_path_as_numbered_list(self):
        result = self._parse(LIFETIME_LOG)
        f = io.StringIO()
        write_project_details(f, result, {"proj": "https://example.com/blob/abc"})
        output = f.getvalue()
        self.assertIn(
            "Notes:\n"
            "1. [src/a.cpp:11](https://example.com/blob/abc/src/a.cpp#L11) "
            "destroyed here\n"
            "2. `/usr/include/c++/string_view:20` expanded from macro 'X'\n"
            "3. [src/a.cpp:12](https://example.com/blob/abc/src/a.cpp#L12) "
            "later used here\n",
            output,
        )
        self.assertEqual(output.count("Notes:"), 2)

    def test_escapes_html_in_notes(self):
        issue = Issue(
            "a.cpp", 1, 1, "warning", "msg", "clang-diagnostic-lifetime-safety-x"
        )
        issue.notes.append(Note("a.cpp", 1, "Calling 'f<int>' & more", True))
        f = io.StringIO()
        write_project_details(f, ProjectResult(name="p", issues=[issue]), {})
        self.assertIn("1. `a.cpp:1` Calling 'f&lt;int&gt;' &amp; more\n", f.getvalue())


class TestAnalyzerNotes(unittest.TestCase):
    def _render(self, check_name, count):
        issue = Issue("a.cpp", 1, 1, "warning", "msg", check_name)
        issue.notes.extend(
            Note("a.cpp", n, f"step {n}", True) for n in range(1, count + 1)
        )
        f = io.StringIO()
        write_project_details(f, ProjectResult(name="p", issues=[issue]), {})
        return f.getvalue()

    def test_keeps_the_end_of_a_long_path(self):
        total = MAX_ANALYZER_NOTES + 5
        output = self._render("clang-analyzer-core.NullDereference", total)
        self.assertIn("_5 earlier notes omitted, see the log._", output)
        self.assertNotIn("step 5\n", output)
        self.assertIn("6. `a.cpp:6` step 6\n", output)
        self.assertIn(f"{total}. `a.cpp:{total}` step {total}\n", output)

    def test_short_path_is_complete(self):
        output = self._render("clang-analyzer-core.NullDereference", MAX_ANALYZER_NOTES)
        self.assertNotIn("omitted", output)
        self.assertIn("1. `a.cpp:1` step 1\n", output)

    def test_other_checks_keep_every_note(self):
        output = self._render("readability-function-cognitive-complexity", 15)
        self.assertNotIn("omitted", output)
        self.assertIn("1. `a.cpp:1` step 1\n", output)

    def test_macro_expansions_are_dropped_from_analyzer_paths(self):
        issue = Issue("a.cpp", 1, 1, "warning", "msg", "clang-analyzer-x")
        issue.notes = [
            Note("a.cpp", 1, "step 1", True),
            Note("a.h", 2, "expanded from macro 'M'", True),
            Note("a.h", 3, "expanded from here", True),
            Note("a.cpp", 4, "step 2", True),
        ]
        f = io.StringIO()
        write_project_details(f, ProjectResult(name="p", issues=[issue]), {})
        output = f.getvalue()
        self.assertNotIn("expanded from", output)
        self.assertNotIn("omitted", output)
        self.assertIn("2. `a.cpp:4` step 2\n", output)


class TestWriteProjectDetails(unittest.TestCase):
    def test_no_issues_no_crash_writes_nothing(self):
        f = io.StringIO()
        result = ProjectResult(name="proj")
        write_project_details(f, result, {})
        self.assertEqual(f.getvalue(), "")

    def test_crash_without_stack_dump(self):
        f = io.StringIO()
        result = ProjectResult(name="proj", has_crash=True)
        write_project_details(f, result, {})
        output = f.getvalue()
        self.assertIn("<details>", output)
        self.assertIn("proj Details (0 warnings, 0 errors, crashed)", output)
        self.assertIn("_Crashed, but the log has no stack dump._", output)

    def test_crash_details_include_stack_dump(self):
        f = io.StringIO()
        result = ProjectResult(
            name="proj",
            has_crash=True,
            crashes=[Crash(check="bugprone-x", lines=STACK_DUMP.splitlines(True))],
        )
        write_project_details(f, result, {})
        output = f.getvalue()
        self.assertIn("1 crash(es)", output)
        self.assertIn("**`bugprone-x`**", output)
        self.assertIn("Stack dump:", output)
        self.assertIn("ASTMatcher: Processing", output)
        self.assertNotIn("no stack dump", output)
        # Nested <details> would break comment slimming.
        self.assertEqual(output.count("<details>"), 1)

    def test_crash_details_group_by_check(self):
        f = io.StringIO()
        crashes = [
            Crash(check="check-a", lines=["Stack dump: a\n"]),
            Crash(check="check-a", lines=["Stack dump: a again\n"]),
            Crash(check="check-b", lines=["Stack dump: b\n"]),
        ]
        result = ProjectResult(name="proj", has_crash=True, crashes=crashes)
        write_project_details(f, result, {})
        output = f.getvalue()
        self.assertIn("proj Details (0 warnings, 0 errors, 3 crashes)", output)
        self.assertIn("**`check-a`** - 2 crash(es)", output)
        self.assertIn("**`check-b`** - 1 crash(es)", output)
        # Only the first occurrence of a check is shown.
        self.assertNotIn("Stack dump: a again", output)

    def test_crash_details_are_capped(self):
        f = io.StringIO()
        crashes = [
            Crash(check=f"check-{i}", lines=[f"Stack dump: {i}\n"])
            for i in range(MAX_CRASH_EXAMPLES + 2)
        ]
        result = ProjectResult(name="proj", has_crash=True, crashes=crashes)
        write_project_details(f, result, {})
        output = f.getvalue()
        self.assertEqual(output.count("Stack dump:"), MAX_CRASH_EXAMPLES)
        self.assertIn("and 2 more crashing check(s)", output)

    def test_warning_with_context(self):
        f = io.StringIO()
        issue = Issue(
            file_path="src/file.cpp",
            line=10,
            col=5,
            severity="warning",
            message="unused var",
            check_name="bugprone-unused",
            context="int x = 0;",
        )
        result = ProjectResult(name="proj", warnings_count=1, issues=[issue])
        write_project_details(f, result, {})
        output = f.getvalue()
        self.assertIn("proj Details (1 warnings, 0 errors, 0 crashes)", output)
        self.assertIn("src/file.cpp", output)
        self.assertIn("unused var", output)
        self.assertIn("`[bugprone-unused]`", output)
        self.assertIn("```cpp", output)
        self.assertIn("int x = 0;", output)

    def test_issue_without_context(self):
        f = io.StringIO()
        issue = Issue(
            file_path="file.cpp",
            line=1,
            col=1,
            severity="error",
            message="msg",
            check_name="check",
        )
        result = ProjectResult(name="proj", errors_count=1, issues=[issue])
        write_project_details(f, result, {})
        output = f.getvalue()
        self.assertNotIn("```cpp", output)

    def test_cppcheck_links(self):
        f = io.StringIO()
        issue = Issue(
            file_path="lib/token.cpp",
            line=42,
            col=3,
            severity="warning",
            message="msg",
            check_name="check",
        )
        urls = {"cppcheck": "https://github.com/danmar/cppcheck/blob/abc123"}
        result = ProjectResult(name="cppcheck", warnings_count=1, issues=[issue])
        write_project_details(f, result, urls)
        output = f.getvalue()
        self.assertIn(
            "https://github.com/danmar/cppcheck/blob/abc123/lib/token.cpp#L42",
            output,
        )

    def test_unknown_project_no_links(self):
        f = io.StringIO()
        issue = Issue(
            file_path="file.cpp",
            line=1,
            col=1,
            severity="warning",
            message="msg",
            check_name="check",
        )
        result = ProjectResult(name="unknown", warnings_count=1, issues=[issue])
        write_project_details(f, result, {})
        output = f.getvalue()
        self.assertIn("file.cpp:1", output)
        self.assertNotIn("https://", output)

    def test_issues_in_order(self):
        f = io.StringIO()
        issues = [
            Issue("a.cpp", 1, 1, "warning", "m1", "c1"),
            Issue("b.cpp", 2, 2, "warning", "m2", "c2"),
            Issue("a.cpp", 3, 3, "warning", "m3", "c3"),
        ]
        result = ProjectResult(name="proj", warnings_count=3, issues=issues)
        write_project_details(f, result, {})
        output = f.getvalue()
        self.assertIn("a.cpp:1", output)
        self.assertIn("b.cpp:2", output)
        self.assertIn("a.cpp:3", output)


class TestGenerateMarkdown(unittest.TestCase):
    def test_generates_file(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            output_path = os.path.join(tmp_dir, "report.md")
            results = [ProjectResult(name="proj", warnings_count=1)]
            generate_markdown(results, output_path)
            self.assertTrue(os.path.exists(output_path))
            with open(output_path) as f:
                content = f.read()
            self.assertIn("Clang-Tidy Integration Test Results", content)

    def test_empty_results(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            output_path = os.path.join(tmp_dir, "report.md")
            generate_markdown([], output_path)
            with open(output_path) as f:
                content = f.read()
            self.assertIn("Clang-Tidy Integration Test Results", content)

    def test_full_pipeline(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            log_content = (
                "/home/_work/cppcheck/lib/tok.cpp:10:5: warning: bad [check-a]\n"
                "    int x;\n"
                "/home/_work/cppcheck/lib/tok.cpp:20:3: error: worse [check-b]\n"
                "Segmentation fault\n"
            )
            log_path = os.path.join(tmp_dir, "cppcheck.log")
            with open(log_path, "w") as f:
                f.write(log_content)

            result = parse_log_file(log_path)
            self.assertEqual(result.warnings_count, 1)
            self.assertEqual(result.errors_count, 1)
            self.assertTrue(result.has_crash)

            urls = {"cppcheck": "https://github.com/danmar/cppcheck/blob/main"}
            output_path = os.path.join(tmp_dir, "report.md")
            generate_markdown([result], output_path, urls)
            with open(output_path) as f:
                content = f.read()
            self.assertIn("CRASH", content)
            self.assertIn("check-a", content)
            self.assertIn("check-b", content)


def _result(name, *diagnostics):
    return ProjectResult(
        name=name,
        issues=[
            Issue(
                file_path=path,
                line=line,
                col=1,
                severity="warning",
                message="msg",
                check_name=check,
            )
            for path, line, check in diagnostics
        ],
    )


def _keys(issues):
    return [(issue.file_path, issue.line, issue.check_name) for issue in issues]


class TestDiffAgainstBaseline(unittest.TestCase):
    def test_new_and_removed_per_project(self):
        pr = [_result("proj", ("a.cpp", 2, "check"), ("a.cpp", 1, "check"))]
        baseline = [_result("proj", ("a.cpp", 2, "check"), ("b.cpp", 3, "check"))]
        [diff] = diff_against_baseline(pr, baseline)
        self.assertEqual((diff.baseline_count, diff.pr_count), (2, 2))
        self.assertEqual(_keys(diff.new), [("a.cpp", 1, "check")])
        self.assertEqual(_keys(diff.removed), [("b.cpp", 3, "check")])

    def test_reworded_message_is_the_same_diagnostic(self):
        pr = [_result("proj", ("a.cpp", 1, "check"))]
        baseline = [_result("proj", ("a.cpp", 1, "check"))]
        baseline[0].issues[0].message = "old wording"
        [diff] = diff_against_baseline(pr, baseline)
        self.assertEqual((diff.new, diff.removed), ([], []))

    def test_other_check_at_same_location_differs(self):
        pr = [_result("proj", ("a.cpp", 1, "check-new"))]
        baseline = [_result("proj", ("a.cpp", 1, "check-old"))]
        [diff] = diff_against_baseline(pr, baseline)
        self.assertEqual(_keys(diff.new), [("a.cpp", 1, "check-new")])
        self.assertEqual(_keys(diff.removed), [("a.cpp", 1, "check-old")])

    def test_project_missing_from_one_run(self):
        pr = [_result("only-pr", ("a.cpp", 1, "check"))]
        baseline = [_result("only-base", ("a.cpp", 1, "check"))]
        diffs = diff_against_baseline(pr, baseline)
        self.assertEqual([d.name for d in diffs], ["only-base", "only-pr"])
        self.assertEqual([len(d.removed) for d in diffs], [1, 0])
        self.assertEqual([len(d.new) for d in diffs], [0, 1])


CURL_URLS = {"curl": "https://github.com/curl/curl/blob/abc"}


class TestWriteBaselineComparison(unittest.TestCase):
    def _write(self, pr, baseline):
        f = io.StringIO()
        write_baseline_comparison(f, pr, baseline, CURL_URLS)
        return f.getvalue()

    def test_table_lists_changed_projects_and_totals(self):
        output = self._write(
            [
                _result("curl", ("lib/a.c", 1, "check")),
                _result("poco", ("x.c", 1, "check")),
                _result("same", ("y.c", 1, "check"), ("y.c", 2, "check")),
            ],
            [
                _result("curl"),
                _result("poco", ("x.c", 1, "check"), ("x.c", 2, "check")),
                _result("same", ("y.c", 1, "check"), ("y.c", 2, "check")),
            ],
        )
        self.assertIn("| Project | Baseline | PR | New | Removed |", output)
        self.assertIn("| **curl** | 0 | 1 | 1 | 0 |", output)
        self.assertIn("| **poco** | 2 | 1 | 0 | 1 |", output)
        self.assertNotIn("**same**", output)
        self.assertIn("| **Total** | 4 | 4 | 1 | 1 |", output)
        self.assertIn("2 diagnostics in 1 other project did not change.", output)

    def test_lists_new_then_removed_collapsed(self):
        output = self._write(
            [_result("curl", ("lib/a.c", 7, "check"))],
            [_result("curl", ("lib/b.c", 9, "check"))],
        )
        new = output.index("<summary><strong>New in PR (1)</strong></summary>")
        removed = output.index("<summary><strong>Removed in PR (1)</strong></summary>")
        self.assertLess(new, removed)
        self.assertNotIn("<details open", output)
        self.assertIn(
            "#### ⚠️ curl: [lib/a.c:7](https://github.com/curl/curl/blob/abc/lib/a.c#L7)",
            output,
        )
        self.assertIn("curl: [lib/b.c:9]", output)

    def test_skips_an_empty_list(self):
        output = self._write([_result("p", ("a.c", 1, "c"))], [_result("p")])
        self.assertIn("New in PR (1)", output)
        self.assertNotIn("Removed in PR", output)

    def test_no_changes(self):
        output = self._write(
            [_result("p", ("a.c", 1, "c"))], [_result("p", ("a.c", 1, "c"))]
        )
        self.assertIn(
            "No diagnostic changes: both runs report the same 1 diagnostic.", output
        )
        self.assertNotIn("| Project |", output)
        self.assertNotIn("<details>", output)

    def test_no_diagnostics_at_all(self):
        output = self._write([_result("p")], [_result("p")])
        self.assertIn("neither run reports any diagnostics", output)

    def test_crash_appeared_and_gone(self):
        def crashed(name):
            return ProjectResult(name=name, has_crash=True)

        output = self._write(
            [crashed("new"), crashed("both"), _result("fixed")],
            [_result("new"), crashed("both"), crashed("fixed")],
        )
        self.assertIn("**Crash appeared in PR:** new\n", output)
        self.assertIn("**Crash gone in PR:** fixed\n", output)
        self.assertNotIn("both", output)
        self.assertLess(
            output.index("Crash appeared"), output.index("No diagnostic changes")
        )

    def test_no_crash_line_without_crash_changes(self):
        output = self._write([_result("p")], [_result("p")])
        self.assertNotIn("Crash", output)

    @patch("testers.generate_report.MAX_DIFF_LIST_CHARS", 200)
    def test_caps_a_long_list(self):
        pr = [_result("p", *((f"file{n}.c", n, "check") for n in range(10)))]
        output = self._write(pr, [_result("p")])
        self.assertIn("New in PR (10)", output)
        shown = output.count("#### ")
        self.assertGreater(shown, 0)
        self.assertLess(shown, 10)
        self.assertIn(f"_...and {10 - shown} more.", output)


class TestWriteAiReportTemplate(unittest.TestCase):
    def _write(self, results, baseline=None):
        f = io.StringIO()
        write_ai_report_template(f, results, CURL_URLS, baseline)
        return f.getvalue()

    def test_lists_every_diagnostic_without_baseline(self):
        output = self._write(
            [_result("curl", ("a.c", 1, "c"), ("b.c", 2, "c")), _result("p")]
        )
        self.assertIn(
            "| 1 | curl | TBD | TBD | "
            "[a.c:1](https://github.com/curl/curl/blob/abc/a.c#L1) |",
            output,
        )
        self.assertIn("| 2 | curl | TBD | TBD |", output)
        self.assertNotIn("New in PR", output)
        self.assertIn(
            "**Summary**: TBD True Positives, TBD False Positives, "
            "TBD Uncertain out of 2 total warnings.",
            output,
        )

    def test_lists_only_changed_diagnostics_with_baseline(self):
        output = self._write(
            [_result("p", ("same.c", 1, "c"), ("new.c", 2, "c"))],
            [_result("p", ("same.c", 1, "c"), ("gone.c", 3, "c"))],
        )
        self.assertNotIn("same.c", output)
        new = output.index("#### New in PR")
        removed = output.index("#### Removed in PR")
        self.assertLess(new, output.index("| 1 | p | TBD | TBD | new.c:2 |"))
        self.assertLess(removed, output.index("| 2 | p | TBD | TBD | gone.c:3 |"))
        summary = (
            "**Summary**: TBD True Positives, TBD False Positives, "
            "TBD Uncertain out of 1 total warnings."
        )
        self.assertEqual(output.count(summary), 2)
        self.assertLess(new, output.index(summary), removed)

    def test_skips_an_empty_table(self):
        output = self._write([_result("p")], [_result("p", ("gone.c", 3, "c"))])
        self.assertNotIn("New in PR", output)
        self.assertIn("| 1 | p | TBD | TBD | gone.c:3 |", output)
        self.assertEqual(output.count("**Summary**"), 1)

    def test_nothing_changed(self):
        output = self._write(
            [_result("p", ("a.c", 1, "c"))], [_result("p", ("a.c", 1, "c"))]
        )
        self.assertIn("_No warnings to analyze._", output)
        self.assertNotIn("| # |", output)
        self.assertNotIn("**Summary**", output)


def _profile(**walls):
    """A run-clang-tidy profile table with the given wall seconds per check."""
    rows = [
        f"    0.0000 (  0.0%)    0.0000 (  0.0%)    0.0000 (  0.0%)"
        f"    {wall:.4f} ( 50.0%)  {check.replace('_', '-')}\n"
        for check, wall in walls.items()
    ]
    return "".join(
        [
            "                          clang-tidy checks profiling\n",
            "  Total Execution Time: 1.0000 seconds (1.0000 wall clock)\n",
            *rows,
        ]
    )


class TestWriteCheckTimes(unittest.TestCase):
    def _write(self, baseline, current):
        f = io.StringIO()
        write_check_times(f, baseline, current)
        return f.getvalue()

    def test_biggest_change_first(self):
        output = self._write(
            {"misc-a": 10.0, "misc-b": 20.0, "misc-gone": 1.0},
            {"misc-a": 30.0, "misc-b": 21.5, "misc-new": 2.0},
        )
        rows = [line for line in output.splitlines() if line.startswith("| `")]
        self.assertEqual(
            rows,
            [
                "| `misc-a` | 10.00 | 30.00 | +20.00 (+200.0%) |",
                "| `misc-new` | - | 2.00 | new |",
                "| `misc-b` | 20.00 | 21.50 | +1.50 (+7.5%) |",
                "| `misc-gone` | 1.00 | - | removed |",
            ],
        )
        self.assertIn("### Check time", output)

    def test_hides_small_changes(self):
        output = self._write(
            {"misc-a": 100.0, "misc-b": 100.0}, {"misc-a": 95.0, "misc-b": 106.0}
        )
        self.assertNotIn("misc-a", output)
        self.assertIn("misc-b", output)
        self.assertEqual(self._write({"misc-a": 100.0}, {"misc-a": 105.0}), "")

    def test_needs_both_profiles(self):
        self.assertEqual(self._write({}, {"misc-a": 1.0}), "")
        self.assertEqual(self._write({"misc-a": 1.0}, {}), "")

    def test_lists_only_the_biggest_changes(self):
        checks = {f"misc-{i:02}": float(i) for i in range(MAX_CHECK_TIMES + 3)}
        output = self._write(checks, {check: 0.0 for check in checks})
        self.assertNotIn("`misc-00`", output)
        self.assertIn(f"`misc-{MAX_CHECK_TIMES + 2:02}`", output)
        self.assertIn("...and 2 more checks.", output)


class TestWriteFixits(unittest.TestCase):
    def _write(self, broken, **counts):
        counts = {"fixes": 3, "sources": 2, **counts}
        f = io.StringIO()
        write_fixits(
            f,
            {"p": FixitResult(broken=broken, **counts)},
            {"p": "https://example.com/blob/c"},
        )
        return f.getvalue()

    def _fix(self, line=1, message="bad <T>", diff="@@ -1 +1 @@\n-a\n+b", sources=1):
        return BrokenFix("a.cpp", line, message, ["check"], diff, "b.cpp", sources)

    def test_nothing_without_fixes(self):
        self.assertEqual(self._write([], fixes=0, sources=0), "")

    def test_all_compile(self):
        self.assertEqual(self._write([]), "All 3 fix-its applied, code compiles.\n\n")
        self.assertEqual(
            self._write([], fixes=1), "1 fix-it applied, code compiles.\n\n"
        )

    def test_files_without_a_result(self):
        self.assertEqual(
            self._write([], unapplied=3, unchecked=1),
            "Fix-its failed to apply in 3 files.\n\n"
            "Fix-its could not be checked in 1 file.\n\n",
        )

    def test_lists_broken_fixes(self):
        output = self._write([self._fix(sources=3)])
        self.assertIn("Fix-its broke the code in 1 place.", output)
        self.assertNotIn("code compiles", output)
        self.assertNotIn("#", output.replace("#L1", ""))
        self.assertIn("[a.cpp:1](https://example.com/blob/c/a.cpp#L1)", output)
        self.assertIn("bad &lt;T&gt; `[check]`", output)
        self.assertIn("Compiling `b.cpp` and 2 other files", output)
        self.assertIn("\n-a\n+b\n", output)

    def test_limits_the_list(self):
        fixes = [self._fix(line, diff="x" * 5000) for line in (1, 2, 3)]
        output = self._write(fixes)
        self.assertIn("...and 2 more", output)
        self.assertEqual(output.count("<details>"), output.count("</details>"))


class TestGenerateReport(unittest.TestCase):
    def test_compares_check_time_with_baseline(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            baseline = os.path.join(tmp_dir, "baseline")
            os.mkdir(baseline)
            for directory, wall in ((tmp_dir, 6.0), (baseline, 2.0)):
                for project in ("one", "two"):
                    with open(os.path.join(directory, f"{project}.log"), "w") as f:
                        f.write(_profile(misc_check=wall / 2))
            output = os.path.join(tmp_dir, "issue.md")
            generate_report(tmp_dir, output, baseline, "abc123")
            with open(output) as f:
                report = f.read()
            self.assertIn("| `misc-check` | 2.00 | 6.00 | +4.00 (+200.0%) |", report)
            self.assertLess(
                report.index("### Check time"), report.index(RESULTS_MARKER)
            )

    def test_baseline_comparison_and_slimming(self):
        from slim_comment import slim_comment

        with tempfile.TemporaryDirectory() as tmp_dir:
            baseline = os.path.join(tmp_dir, "baseline")
            os.mkdir(baseline)
            for directory, message, elapsed in (
                (tmp_dir, "PR warning", 2.0),
                (baseline, "Baseline warning", 3.0),
            ):
                with open(os.path.join(directory, "proj.log"), "w") as f:
                    f.write(
                        f"/proj/a.cpp:1:1: warning: {message} [check]\n\n"
                        f"CTIT analysis elapsed seconds: {elapsed:.6f}\n"
                    )
            output = os.path.join(tmp_dir, "issue.md")
            generate_report(tmp_dir, output, baseline, "abc123")
            with open(output) as f:
                report = f.read()
            self.assertGreater(report.index("abc123"), report.index("Baseline results"))
            self.assertNotIn("### Check time", report)
            self.assertIn("PR warning", report)
            self.assertIn("Baseline warning", report)
            self.assertIn("| 2.00 |", report)
            self.assertIn("| 3.00 |", report)
            # Same location and check, only the message differs.
            self.assertIn(
                "No diagnostic changes: both runs report the same 1 diagnostic.", report
            )
            self.assertLess(
                report.index("## Changes against baseline"),
                report.index(RESULTS_MARKER),
            )
            # Everything after the changes is collapsed.
            sections = [
                report.index(f"<summary><strong>{title}</strong></summary>")
                for title in (
                    "PR results",
                    "Baseline results",
                    "PR diagnostics",
                    "Baseline diagnostics",
                )
            ]
            self.assertLess(report.index(RESULTS_MARKER), sections[0])
            self.assertEqual(sections, sorted(sections))
            self.assertNotIn("## PR results", report)
            self.assertEqual(report.count("<details>"), report.count("</details>"))

            oversized = report.replace("PR warning", "x" * 70000)
            slimmed = slim_comment(oversized, "https://example.com/artifact")
            self.assertIn("## Changes against baseline", slimmed)
            self.assertIn("<summary><strong>PR results</strong></summary>", slimmed)
            self.assertIn("| 3.00 |", slimmed)
            self.assertIn("https://example.com/artifact", slimmed)
            self.assertNotIn("PR diagnostics", slimmed)
            self.assertNotIn("Baseline warning", slimmed)

    def test_baseline_report_skips_empty_diagnostics(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            output = os.path.join(tmp_dir, "issue.md")
            fixed = ProjectResult(name="proj")
            before = _result("proj", ("a.cpp", 1, "check"))
            generate_markdown([fixed], output, baseline_results=[before])
            with open(output) as f:
                report = f.read()
            self.assertIn("Removed in PR (1)", report)
            self.assertNotIn("PR diagnostics", report)
            self.assertIn("Baseline diagnostics", report)

    def test_report_without_baseline_is_not_collapsed(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            output = os.path.join(tmp_dir, "issue.md")
            generate_markdown([_result("proj", ("a.cpp", 1, "check"))], output)
            with open(output) as f:
                report = f.read()
            self.assertTrue(
                report.startswith("### Clang-Tidy Integration Test Results")
            )
            self.assertNotIn("PR results", report)
            self.assertIn("proj Details", report)

    def test_unavailable_baseline(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            output = os.path.join(tmp_dir, "issue.md")
            generate_markdown(
                [ProjectResult(name="proj")], output, baseline_revision="abc123"
            )
            with open(output) as f:
                report = f.read()
            self.assertTrue(report.startswith("Check unavailable in baseline"))
            self.assertGreater(report.index("abc123"), report.index("**proj**"))
            self.assertNotIn("## Baseline results", report)
            self.assertNotIn("## Changes against baseline", report)
            self.assertNotIn(RESULTS_MARKER, report)

    def test_exits_when_log_dir_missing(self):
        with self.assertRaises(SystemExit) as ctx:
            generate_report("/nonexistent/logs", "out.md")
        self.assertEqual(ctx.exception.code, 1)

    def test_exits_when_no_log_files(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            with self.assertRaises(SystemExit) as ctx:
                generate_report(tmp_dir, "out.md")
            self.assertEqual(ctx.exception.code, 0)

    @patch("testers.generate_report.load_projects", side_effect=OSError)
    def test_generates_report_without_config(self, mock_load):
        with tempfile.TemporaryDirectory() as tmp_dir:
            log_path = os.path.join(tmp_dir, "proj.log")
            with open(log_path, "w") as f:
                f.write("/path/file.cpp:1:1: warning: msg [check]\n")

            output_path = os.path.join(tmp_dir, "report.md")
            generate_report(tmp_dir, output_path)

            self.assertTrue(os.path.exists(output_path))
            with open(output_path) as f:
                content = f.read()
            self.assertIn("Clang-Tidy Integration Test Results", content)
            self.assertIn("check", content)

    def test_generates_report_end_to_end(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            log_path = os.path.join(tmp_dir, "proj.log")
            with open(log_path, "w") as f:
                f.write("/path/proj/src/a.cpp:10:5: warning: bad [check-a]\n")

            output_path = os.path.join(tmp_dir, "report.md")
            generate_report(tmp_dir, output_path)

            with open(output_path) as f:
                content = f.read()
            self.assertIn("| **proj** |", content)
            self.assertIn("check-a", content)


if __name__ == "__main__":
    unittest.main()

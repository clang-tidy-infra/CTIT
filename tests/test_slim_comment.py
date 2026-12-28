import io
import os
import sys
import tempfile
import unittest

from slim_comment import GITHUB_COMMENT_LIMIT, insert_ai_analysis, slim_comment
from testers.generate_report import (
    AI_MARKER,
    DIAGNOSTICS_MARKER,
    MAX_ANALYZER_NOTES,
    RESULTS_MARKER,
    Issue,
    Note,
    ProjectResult,
    write_project_details,
)

ARTIFACT_URL = "https://github.com/org/repo/actions/runs/1/artifacts/2"

_SUMMARY = """\
### Clang-Tidy Integration Test Results

| Project | Status | Warnings | Errors | Crash |
| :--- | :--- | :--- | :--- | :--- |
| **cppcheck** | ⚠️ Warnings | 3 | 0 | - |
| **poco** | ✅ Pass | 0 | 0 | - |

---
"""

_PROJECT_DETAILS = """\
<details>
<summary><strong>cppcheck Details (3 warnings, 0 errors, 0 crashes)</strong></summary>

#### ⚠️ [lib/token.cpp:10](https://github.com/danmar/cppcheck/blob/main/lib/token.cpp#L10)
bad usage `[misc-use-braced-initialization]`
  ```cpp
  int x = foo();
  ```

</details>
"""

_AI_ANALYSIS = """\
<details>
<summary><b>AI False-Positive Analysis</b></summary>

| # | Project | Location | Check | Verdict | Rationale |
| :--- | :--- | :--- | :--- | :--- | :--- |
| 1 | cppcheck | lib/token.cpp:10 | misc-use-braced-initialization | TP | clearly wrong |

**Summary**: 1 True Positive, 0 False Positives, 0 Uncertain out of 1 total warnings.

</details>
"""

# Small enough to fit within the GitHub limit.
SMALL_REPORT = _SUMMARY + "\n" + _PROJECT_DETAILS + "\n" + _AI_ANALYSIS


def _huge_ai(size: int = GITHUB_COMMENT_LIMIT) -> str:
    return (
        "<details>\n<summary><b>AI False-Positive Analysis</b></summary>\n"
        + "x" * size
        + "\n</details>\n"
    )


def _noted_details(count: int = 100) -> str:
    """Renders analyzer warnings whose paths are longer than the shown notes."""
    issues = []
    for n in range(count):
        issue = Issue(
            f"src/file{n}.cpp", n + 1, 1, "warning", "bad", "clang-analyzer-x"
        )
        issue.notes = [
            Note(f"src/file{n}.cpp", step, f"step {step}", True)
            for step in range(1, MAX_ANALYZER_NOTES + 3)
        ]
        issues.append(issue)
    f = io.StringIO()
    write_project_details(
        f,
        ProjectResult(name="simbody", warnings_count=count, issues=issues),
        {"simbody": "https://github.com/simbody/simbody/blob/" + "0" * 40},
    )
    return f.getvalue()


def _huge_project_details() -> str:
    return (
        "<details>\n<summary><strong>cppcheck Details (9999 warnings, 0 errors, 0 crashes)</strong></summary>\n"
        + "x" * GITHUB_COMMENT_LIMIT
        + "\n</details>\n"
    )


class TestSlimComment(unittest.TestCase):
    def test_fits_returned_unchanged(self):
        result = slim_comment(SMALL_REPORT, ARTIFACT_URL)
        self.assertEqual(result, SMALL_REPORT)
        self.assertIn("cppcheck Details", result)
        self.assertIn("AI False-Positive Analysis", result)

    def test_huge_ai_is_stripped(self):
        content = _SUMMARY + "\n" + _PROJECT_DETAILS + "\n" + _huge_ai()
        assert len(content) > GITHUB_COMMENT_LIMIT
        result = slim_comment(content, ARTIFACT_URL)
        self.assertNotIn("AI False-Positive Analysis", result)
        self.assertIn("cppcheck Details", result)
        self.assertIn(
            f"[Full per-project details in workflow artifacts]({ARTIFACT_URL})",
            result,
        )
        # Nothing to say about notes the report never had.
        self.assertNotIn("notes are omitted", result)
        self.assertLessEqual(len(result), GITHUB_COMMENT_LIMIT)

    def test_huge_ai_and_findings_both_stripped(self):
        content = _SUMMARY + "\n" + _huge_project_details() + "\n" + _huge_ai()
        assert len(content) > GITHUB_COMMENT_LIMIT
        result = slim_comment(content, ARTIFACT_URL)
        self.assertNotIn("AI False-Positive Analysis", result)
        self.assertNotIn("cppcheck Details", result)

    def test_huge_findings_alone_triggers_slim(self):
        content = _SUMMARY + "\n" + _huge_project_details()
        result = slim_comment(content, ARTIFACT_URL)
        self.assertNotIn("cppcheck Details", result)
        self.assertIn(ARTIFACT_URL, result)

    def test_slim_keeps_summary_table(self):
        content = _SUMMARY + "\n" + _huge_project_details() + "\n" + _huge_ai()
        result = slim_comment(content, ARTIFACT_URL)
        self.assertIn("Clang-Tidy Integration Test Results", result)
        self.assertIn("| **cppcheck** |", result)
        self.assertTrue(result.endswith("\n"))

    def test_no_details_blocks_fits(self):
        result = slim_comment(_SUMMARY, ARTIFACT_URL)
        self.assertEqual(result, _SUMMARY)

    def test_empty_content_fits(self):
        result = slim_comment("", ARTIFACT_URL)
        self.assertEqual(result, "")

    def test_exactly_at_limit_fits(self):
        content = "x" * GITHUB_COMMENT_LIMIT
        result = slim_comment(content, ARTIFACT_URL)
        self.assertEqual(result, content)

    def test_one_over_limit_triggers_slimming(self):
        content = "x" * (GITHUB_COMMENT_LIMIT + 1)
        result = slim_comment(content, ARTIFACT_URL)
        self.assertIn(ARTIFACT_URL, result)


class TestSlimCommentNotes(unittest.TestCase):
    """Notes are dropped before the AI analysis and the findings."""

    def test_notes_are_stripped_before_findings(self):
        details = _noted_details()
        content = _SUMMARY + "\n" + details
        assert len(content) > GITHUB_COMMENT_LIMIT
        result = slim_comment(content, ARTIFACT_URL)
        self.assertIn("simbody Details (100 warnings", result)
        self.assertIn("src/file99.cpp:100", result)
        self.assertIn("bad `[clang-analyzer-x]`", result)
        self.assertNotIn("Notes:", result)
        self.assertNotIn("step 1", result)
        self.assertNotIn("earlier notes omitted", result)
        self.assertIn("_Diagnostic notes are omitted", result)
        self.assertIn(ARTIFACT_URL, result)
        self.assertEqual(result.count("<details>"), result.count("</details>"))
        self.assertLessEqual(len(result), GITHUB_COMMENT_LIMIT)

    def test_notes_are_stripped_before_ai_analysis(self):
        content = _SUMMARY + "\n" + _noted_details() + "\n" + _AI_ANALYSIS
        assert len(content) > GITHUB_COMMENT_LIMIT
        result = slim_comment(content, ARTIFACT_URL)
        self.assertIn("AI False-Positive Analysis", result)
        self.assertIn("simbody Details", result)
        self.assertNotIn("Notes:", result)
        self.assertLessEqual(len(result), GITHUB_COMMENT_LIMIT)

    def test_diagnostics_are_dropped_before_the_ai_analysis(self):
        # Stripping the notes alone is not enough.
        content = _SUMMARY + "\n" + _noted_details() + "\n" + _huge_ai(50_000)
        result = slim_comment(content, ARTIFACT_URL)
        self.assertIn("AI False-Positive Analysis", result)
        self.assertNotIn("simbody Details", result)
        self.assertIn(ARTIFACT_URL, result)
        self.assertLessEqual(len(result), GITHUB_COMMENT_LIMIT)


class TestAiAnalysisFirst(unittest.TestCase):
    """Issue #388 lost its AI analysis but kept 45K of project details."""

    REPORT = _SUMMARY + "\n" + DIAGNOSTICS_MARKER + "\n" + _PROJECT_DETAILS

    def test_goes_before_the_diagnostics(self):
        content = insert_ai_analysis(self.REPORT, "| 1 | cppcheck | TP |\n")
        ai = content.index("AI False-Positive Analysis")
        self.assertLess(content.index("| **cppcheck** |"), ai)
        self.assertLess(ai, content.index(DIAGNOSTICS_MARKER))
        self.assertLess(
            content.index("| 1 | cppcheck | TP |"), content.index("cppcheck Details")
        )
        self.assertEqual(content.count("<details>"), content.count("</details>"))

    def test_goes_last_without_diagnostics(self):
        content = insert_ai_analysis(_SUMMARY, "table\n")
        self.assertTrue(content.startswith(_SUMMARY))
        self.assertTrue(content.rstrip().endswith("</details>"))

    def test_survives_when_the_diagnostics_do_not_fit(self):
        report = _SUMMARY + "\n" + DIAGNOSTICS_MARKER + "\n" + _huge_project_details()
        content = insert_ai_analysis(report, _AI_ANALYSIS)
        result = slim_comment(content, ARTIFACT_URL)
        self.assertIn("| 1 | cppcheck | lib/token.cpp:10 |", result)
        self.assertNotIn("cppcheck Details", result)
        self.assertLess(
            result.index("AI False-Positive Analysis"), result.index(ARTIFACT_URL)
        )
        self.assertLessEqual(len(result), GITHUB_COMMENT_LIMIT)


class TestSlimCommentPrefix(unittest.TestCase):
    """The comment always keeps its opening, which is where markers live."""

    MARKER = "<!-- ctit-run sha=ea6429df66a95822a3ad5617479c53158b07b57f -->\n\n"

    def test_prefix_survives_when_nothing_is_stripped(self):
        content = self.MARKER + _SUMMARY
        self.assertTrue(slim_comment(content, ARTIFACT_URL).startswith(self.MARKER))

    def test_prefix_survives_when_ai_analysis_is_stripped(self):
        content = self.MARKER + _SUMMARY + _PROJECT_DETAILS + _AI_ANALYSIS * 4000
        result = slim_comment(content, ARTIFACT_URL)
        self.assertTrue(result.startswith(self.MARKER))
        self.assertLessEqual(len(result), GITHUB_COMMENT_LIMIT)

    def test_prefix_survives_when_everything_is_stripped(self):
        content = self.MARKER + _SUMMARY + _PROJECT_DETAILS * 4000 + _AI_ANALYSIS
        result = slim_comment(content, ARTIFACT_URL)
        self.assertTrue(result.startswith(self.MARKER))
        self.assertLessEqual(len(result), GITHUB_COMMENT_LIMIT)


class TestSlimCommentBaseline(unittest.TestCase):
    """Only the results after RESULTS_MARKER are trimmed, never the changes."""

    CHANGES = (
        "## Changes against baseline\n\n"
        "| Project | Baseline | PR | New | Removed |\n"
        "| :--- | ---: | ---: | ---: | ---: |\n"
        "| **cppcheck** | 0 | 1 | 1 | 0 |\n"
        "| **Total** | 0 | 1 | 1 | 0 |\n\n"
        "<details>\n<summary><strong>New in PR (1)</strong></summary>\n\n"
        "#### ⚠️ cppcheck: lib/token.cpp:10\nbad usage `[check]`\n"
        "\n</details>\n\n"
    )

    def _report(self, results):
        return self.CHANGES + RESULTS_MARKER + "\n\n" + results

    def _report_with_ai(self, ai, results):
        changes = self.CHANGES.replace("<details>", AI_MARKER + "\n\n<details>", 1)
        return insert_ai_analysis(changes + RESULTS_MARKER + "\n\n" + results, ai)

    def test_ai_analysis_is_the_first_collapsed_block(self):
        content = self._report_with_ai("verdicts", _SUMMARY)
        self.assertLess(content.index("| **Total** |"), content.index("verdicts"))
        self.assertLess(content.index("verdicts"), content.index("New in PR (1)"))

    def test_leading_ai_analysis_outlives_the_diagnostics(self):
        content = self._report_with_ai("verdicts", _SUMMARY + _huge_project_details())
        result = slim_comment(content, ARTIFACT_URL)
        self.assertIn("verdicts", result)
        self.assertNotIn("cppcheck Details", result)
        self.assertLessEqual(len(result), GITHUB_COMMENT_LIMIT)

    def test_huge_leading_ai_analysis_is_stripped(self):
        ai = "x" * GITHUB_COMMENT_LIMIT
        content = self._report_with_ai(ai, _SUMMARY + _PROJECT_DETAILS)
        result = slim_comment(content, ARTIFACT_URL)
        self.assertNotIn("AI False-Positive Analysis", result)
        self.assertIn("New in PR (1)", result)
        self.assertIn("cppcheck Details", result)
        self.assertLessEqual(len(result), GITHUB_COMMENT_LIMIT)

    def test_changes_survive_when_ai_analysis_is_stripped(self):
        content = self._report(_SUMMARY + _PROJECT_DETAILS + _huge_ai())
        result = slim_comment(content, ARTIFACT_URL)
        self.assertTrue(result.startswith(self.CHANGES))
        self.assertIn("cppcheck Details", result)
        self.assertNotIn("AI False-Positive Analysis", result)
        self.assertLessEqual(len(result), GITHUB_COMMENT_LIMIT)

    def test_changes_survive_when_everything_is_stripped(self):
        content = self._report(_SUMMARY + _huge_project_details() + _huge_ai())
        result = slim_comment(content, ARTIFACT_URL)
        self.assertTrue(result.startswith(self.CHANGES))
        self.assertIn("New in PR (1)", result)
        self.assertIn("| **cppcheck** | ⚠️ Warnings |", result)
        self.assertNotIn("cppcheck Details", result)
        self.assertIn(ARTIFACT_URL, result)
        self.assertLessEqual(len(result), GITHUB_COMMENT_LIMIT)

    def _collapsed(self, title, body):
        return f"<details>\n<summary><strong>{title}</strong></summary>\n\n{body}\n</details>\n\n"

    def _collapsed_report(self, diagnostics, ai=""):
        return self._report(
            self._collapsed("PR results", _SUMMARY)
            + DIAGNOSTICS_MARKER
            + "\n\n"
            + self._collapsed("PR diagnostics", diagnostics)
            + ai
        )

    def test_ai_analysis_after_nested_blocks_is_stripped(self):
        content = self._collapsed_report(_PROJECT_DETAILS, _huge_ai())
        result = slim_comment(content, ARTIFACT_URL)
        self.assertIn("cppcheck Details", result)
        self.assertNotIn("AI False-Positive Analysis", result)
        self.assertEqual(result.count("<details>"), result.count("</details>"))
        self.assertLessEqual(len(result), GITHUB_COMMENT_LIMIT)

    def test_collapsed_tables_survive_when_diagnostics_are_stripped(self):
        content = self._collapsed_report(_huge_project_details(), _huge_ai())
        result = slim_comment(content, ARTIFACT_URL)
        self.assertTrue(result.startswith(self.CHANGES))
        self.assertIn("| **cppcheck** | ⚠️ Warnings |", result)
        self.assertNotIn("PR diagnostics", result)
        self.assertEqual(result.count("<details>"), result.count("</details>"))
        self.assertIn(ARTIFACT_URL, result)
        self.assertLessEqual(len(result), GITHUB_COMMENT_LIMIT)


class TestSlimCommentCLI(unittest.TestCase):
    def _run(
        self, content: str, artifact_url: str, ai_report: str | None = None
    ) -> tuple[str, str, int]:
        with tempfile.TemporaryDirectory() as tmp_dir:
            path = os.path.join(tmp_dir, "issue.md")
            with open(path, "w") as f:
                f.write(content)

            import subprocess

            extra = ["--ai-report", ai_report] if ai_report else []
            proc = subprocess.run(
                [sys.executable, "slim_comment.py", path, artifact_url, *extra],
                capture_output=True,
                text=True,
                check=False,
            )
            result_content = ""
            if os.path.exists(path):
                with open(path) as f:
                    result_content = f.read()
            return result_content, proc.stderr, proc.returncode

    def test_small_report_unchanged(self):
        content, _, code = self._run(SMALL_REPORT, ARTIFACT_URL)
        self.assertEqual(code, 0)
        self.assertEqual(content, SMALL_REPORT)

    def test_large_report_edits_file_in_place(self):
        large = _SUMMARY + "\n" + _huge_project_details() + "\n" + _huge_ai()
        content, _, code = self._run(large, ARTIFACT_URL)
        self.assertEqual(code, 0)
        self.assertNotIn("AI False-Positive Analysis", content)
        self.assertIn(ARTIFACT_URL, content)

    def test_adds_the_ai_report_if_it_exists(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            report = os.path.join(tmp_dir, "report.md")
            with open(report, "w") as f:
                f.write("| 1 | cppcheck | TP |\n")
            content, _, code = self._run(SMALL_REPORT, ARTIFACT_URL, report)
            self.assertEqual(code, 0)
            self.assertIn("| 1 | cppcheck | TP |", content)
            missing = os.path.join(tmp_dir, "missing.md")
            content, _, code = self._run(SMALL_REPORT, ARTIFACT_URL, missing)
            self.assertEqual(code, 0)
            self.assertEqual(content, SMALL_REPORT)

    def test_missing_file_exits_nonzero(self):
        import subprocess

        proc = subprocess.run(
            [sys.executable, "slim_comment.py", "/nonexistent/issue.md", ARTIFACT_URL],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("Error reading", proc.stderr)

    def test_warns_when_still_over_limit(self):
        # Over the limit with no <details> blocks, so nothing can be trimmed.
        huge = "x" * (GITHUB_COMMENT_LIMIT + 1)
        _, stderr, code = self._run(huge, ARTIFACT_URL)
        self.assertEqual(code, 0)
        self.assertIn("Warning", stderr)


if __name__ == "__main__":
    unittest.main()

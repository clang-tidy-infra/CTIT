import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

from testers.fixits import (
    MAX_DIFF_LINES,
    BrokenFix,
    FixitResult,
    check_fixits,
    read_results,
    write_result,
)

CLANG = shutil.which("clang")
APPLY_TOOL = shutil.which("clang-apply-replacements")

FAKE_APPLY_TOOL = """#!{python}
import json, pathlib, sys
data = json.loads(pathlib.Path(sys.argv[-1], "fixes.yaml").read_text())
fixes = [r for d in data["Diagnostics"] for r in d["DiagnosticMessage"]["Replacements"]]
for fix in sorted(fixes, key=lambda fix: -fix["Offset"]):
    path = pathlib.Path(fix["FilePath"])
    text = path.read_text()
    start, end = fix["Offset"], fix["Offset"] + fix["Length"]
    path.write_text(text[:start] + fix["ReplacementText"] + text[end:])
"""


class TestResults(unittest.TestCase):
    def test_round_trip(self):
        fix = BrokenFix("a.c", 1, "m", ["c"], "diff", "a.c")
        result = FixitResult(fixes=2, sources=1, broken=[fix])
        with tempfile.TemporaryDirectory() as tmp_dir:
            write_result(tmp_dir, "p", result)
            self.assertEqual(read_results(tmp_dir), {"p": result})
            write_result(tmp_dir, "p", None)
            self.assertEqual(read_results(tmp_dir), {})


@unittest.skipUnless(CLANG, "needs clang")
class TestCheckFixits(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = os.path.realpath(tmp.name)
        self.fixes_dir = os.path.join(self.root, "fixes")
        self.source_dir = os.path.join(self.root, "src")
        os.mkdir(self.fixes_dir)
        os.mkdir(self.source_dir)
        self.commands = []

    def _path(self, name):
        return os.path.join(self.source_dir, name)

    def _add(self, name, text, *diagnostics):
        Path(self._path(name)).write_text(text)
        if not name.endswith(".c"):
            return
        self.commands.append(
            {
                "directory": self.source_dir,
                "file": name,
                "command": f"{CLANG} -Werror -Wunused-variable -o x.o -c {name}",
            }
        )
        fixes = {"MainSourceFile": self._path(name), "Diagnostics": diagnostics}
        Path(self.fixes_dir, f"{name}.yaml").write_text(json.dumps(fixes))

    def _check(self, apply_tool=APPLY_TOOL):
        Path(self.source_dir, "compile_commands.json").write_text(
            json.dumps(self.commands)
        )
        if not apply_tool:
            apply_tool = os.path.join(self.root, "apply")
            Path(apply_tool).write_text(FAKE_APPLY_TOOL.format(python=sys.executable))
            os.chmod(apply_tool, 0o755)
        return check_fixits(
            self.fixes_dir, self.source_dir, self.source_dir, apply_tool
        )

    def _replace(self, name, text, old, new, check="my-check"):
        """A diagnostic whose fix replaces *old* with *new*."""
        place = {"FilePath": self._path(name)}
        offset = text.index(old)
        fix = {"Offset": offset, "Length": len(old), "ReplacementText": new}
        return {
            "DiagnosticName": check,
            "DiagnosticMessage": {
                "Message": "message",
                **place,
                "FileOffset": offset,
                "Replacements": [{**place, **fix}],
            },
            "BuildDirectory": self.source_dir,
        }

    def test_working_fix_leaves_the_sources_alone(self):
        text = "int f(void) { return 1; }\n"
        self._add("a.c", text, self._replace("a.c", text, "1", "2"))
        self.assertEqual(self._check(), FixitResult(fixes=1, sources=1))
        self.assertEqual(Path(self._path("a.c")).read_text(), text)

    def test_new_warning_is_not_a_broken_fix(self):
        text = "int f(int x) { return x; }\n"
        fix = self._replace("a.c", text, "return x;", "int y; return x;")
        self._add("a.c", text, fix)
        self.assertEqual(self._check().broken, [])

    def test_reports_broken_fix(self):
        text = "\n" * 9 + "int f(void) { return 1; }\n" + "\n" * 9
        text += "int g(void) { return 2; }\n"
        self._add(
            "a.c",
            text,
            self._replace("a.c", text, "1", "\n  bad", "bad-check"),
            self._replace("a.c", text, "2", "3", "good-check"),
        )
        result = self._check()
        self.assertEqual((result.fixes, result.unchecked), (2, 0))
        (broken,) = result.broken
        self.assertEqual((broken.file, broken.line), ("a.c", 10))
        self.assertIn("undeclared identifier 'bad'", broken.message)
        self.assertEqual(broken.checks, ["bad-check"])
        self.assertIn("+  bad; }", broken.diff)
        self.assertNotIn("return 3", broken.diff)

    def test_broken_header_is_reported_once(self):
        header = "static int h(void) { return 1; }\n"
        self._add("h.h", header)
        for name in ("a.c", "b.c"):
            fix = self._replace("h.h", header, "1", "bad")
            self._add(name, '#include "h.h"\n', fix)
        result = self._check()
        self.assertEqual((result.fixes, result.sources), (1, 2))
        (broken,) = result.broken
        self.assertEqual(
            (broken.file, broken.source, broken.sources), ("h.h", "a.c", 2)
        )

    def test_error_away_from_the_fix_shows_the_change(self):
        text = "int f(void);\n" + "\n" * 20 + "int g(void) { return f(); }\n"
        self._add(
            "a.c", text, self._replace("a.c", text, "int f(void)", "int k;\nint l")
        )
        (broken,) = self._check().broken
        self.assertEqual((broken.file, broken.line), ("a.c", 22))
        self.assertIn("-int f(void);", broken.diff)

    def test_long_diff_is_cut_around_the_error(self):
        text = "".join(f"int v{i} = 1;\n" for i in range(100))
        fixes = [
            self._replace("a.c", text, f"v{i} = 1", f"v{i} = {'bad' if i == 60 else 2}")
            for i in range(100)
        ]
        self._add("a.c", text, *fixes)
        (broken,) = self._check().broken
        self.assertIn("+int v60 = bad;", broken.diff)
        self.assertLessEqual(broken.diff.count("\n"), MAX_DIFF_LINES + 1)

    def test_source_that_never_compiled_is_unchecked(self):
        text = "int f(void) { return broken; }\nint x = 1;\n"
        self._add("a.c", text, self._replace("a.c", text, "1", "2"))
        self.assertEqual(self._check(), FixitResult(fixes=1, sources=1, unchecked=1))

    def test_source_with_a_compile_error_is_not_fixed(self):
        text = "int x = 1;\n"
        error = self._replace("a.c", text, "x", "y", "clang-diagnostic-error")
        self._add("a.c", text, error, self._replace("a.c", text, "1", "bad"))
        self.assertEqual(self._check(), FixitResult())

    def test_fixes_of_notes_are_ignored(self):
        text = "int x = 1;\n"
        fix = self._replace("a.c", text, "1", "2")
        note = self._replace("a.c", text, "x", "bad bad")["DiagnosticMessage"]
        self._add("a.c", text, {**fix, "Notes": [note]})
        self.assertEqual(self._check(), FixitResult(fixes=1, sources=1))

    def test_conflicting_fixes_are_unchecked(self):
        text = "int x = 1;\n"
        fix = self._replace("a.c", text, "1", "2")
        self._add("a.c", text, fix)
        failing_tool = shutil.which("false")
        self.assertEqual(
            self._check(failing_tool), FixitResult(fixes=1, sources=1, unchecked=1)
        )

    def test_source_without_a_compile_command_is_unchecked(self):
        text = "int x = 1;\n"
        self._add("a.c", text, self._replace("a.c", text, "1", "2"))
        self.commands.clear()
        self.assertEqual(self._check(), FixitResult(fixes=1, sources=1, unchecked=1))


if __name__ == "__main__":
    unittest.main()

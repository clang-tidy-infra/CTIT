import tempfile
import unittest
from pathlib import Path

from pr_watcher.clang_diagnostics import (
    GROUPS_TD,
    load_diagnostic_groups,
    new_clang_diagnostics,
)

SEMA = "clang/include/clang/Basic/DiagnosticSemaKinds.td"
GROUP = '+def InvalidPureAttribute : DiagGroup<"invalid-pure-attribute">;'
PURE = """+def warn_pure_function_writes_argument : Warning<
+  "function declared %select{'pure'|'const'}0 stores through "
+  "parameter %2; this violates the attribute's contract">,
+  InGroup<InvalidPureAttribute>;
+def warn_pure_function_writes_global : Warning<"stores to a global">,
+  InGroup<InvalidPureAttribute>;
+def note_pure_function_declared_here : Note<"declared here">;"""
FENV = """+def warn_fenv_access_no_exception_semantics_or_rounding_mode : Warning<
+  "'%0' used without enabling strict floating-point exception semantics;"
+  " use '#pragma STDC FENV_ACCESS ON'">,
+  InGroup<DiagGroup<"fenv-access">>;"""


def diagnostic_files(kinds, groups="", *tests):
    return [
        {"filename": SEMA, "patch": "@@ -1,0 +1,5 @@\n" + kinds},
        {"filename": GROUPS_TD, "patch": "@@ -1,0 +1 @@\n" + groups},
        *({"filename": "clang/test/" + test} for test in tests),
    ]


class TestClangDiagnostics(unittest.TestCase):
    def test_two_warnings_in_one_named_group(self):
        """llvm/llvm-project#217817."""
        files = diagnostic_files(PURE, GROUP, "Sema/attr-const-pure.c")
        self.assertEqual(new_clang_diagnostics(files), {"invalid-pure-attribute": "c"})

    def test_inline_group_and_mixed_tests(self):
        """llvm/llvm-project#199009."""
        files = diagnostic_files(
            FENV, "", "Sema/fenv-access.c", "Sema/fenv-access-unevaluated.cpp"
        )
        self.assertEqual(new_clang_diagnostics(files), {"fenv-access": "cpp"})

    def test_multiline_groups_and_default_language(self):
        files = diagnostic_files(
            """+def warn_a : Warning<"first">, InGroup<
+  Example>, DefaultIgnore;
+def ext_b : ExtWarn<"second">,
+  InGroup<DiagGroup<
+    "c++26-extra", [], Docs>>;""",
            """+def Example
+  : DiagGroup<"example">;""",
        )
        self.assertEqual(
            new_clang_diagnostics(files), {"example": "cpp", "c++26-extra": "cpp"}
        )

    def test_reformat_moves_and_inline_to_named_conversion(self):
        files = diagnostic_files(
            """-def warn_old : Warning<"old">, InGroup<DiagGroup<"existing">>;
+def warn_old : Warning<"new">,
+  InGroup<Existing>;
-def warn_moved : Warning<"...">, InGroup<DiagGroup<"moved">>;
@@ -99,0 +100,2 @@
+def warn_moved : Warning<"...">,
+  InGroup<DiagGroup<"moved">>;""",
            '+def Existing : DiagGroup<"existing">;',
        )
        self.assertEqual(new_clang_diagnostics(files), {})

    def test_reflow_context_and_text_changes_are_not_new_flags(self):
        files = diagnostic_files(
            """ def warn_old : Warning<
-  "old">,
+  "new">,
   InGroup<DiagGroup<"existing">>;""",
            """-def Old : DiagGroup<"old">;
+def Old :
+  DiagGroup<"old">;""",
        )
        self.assertEqual(new_clang_diagnostics(files), {})

    def test_no_alias_or_unreferenced_flag(self):
        files = diagnostic_files(
            '+def warn_x : Warning<"x">, InGroup<Other>;',
            GROUP
            + '\n+def Alias : DiagGroup<"alias", [Other]>;\n+def : DiagGroup<"empty">;',
        )
        self.assertEqual(new_clang_diagnostics(files), {})

    def test_ignores_other_diagnostic_classes_and_stops_at_record_end(self):
        for kind in ("Note", "Error", "Remark", "Trap"):
            with self.subTest(kind=kind):
                files = diagnostic_files(
                    '+def warn_a : Warning<"a">;\n' + FENV.replace("Warning", kind)
                )
                self.assertEqual(new_clang_diagnostics(files), {})

    def test_does_not_join_unrelated_hunks(self):
        files = diagnostic_files("""+def warn_a : Warning<"x">,
@@ -50 +51 @@ def warn_b : Warning<
+ InGroup<DiagGroup<"unrelated">>;""")
        self.assertEqual(new_clang_diagnostics(files), {})

    def test_ignores_comments_messages_and_documentation(self):
        example = 'def warn_a : Warning<"x">, InGroup<DiagGroup<"example">>;'
        files = diagnostic_files(
            f"""+// {example}
+/* {example} */
+def warn_b : Warning<"InGroup<InvalidPureAttribute>">;
+let Documentation = [{{
+{example}
+}}];""",
            GROUP,
        )
        files.append(
            {"filename": "clang/docs/ReleaseNotes.md", "patch": "+-Wsomething"}
        )
        self.assertEqual(new_clang_diagnostics(files), {})

    def test_ignores_non_frontend_files_and_missing_patches(self):
        for component in ("Driver", "CodeGen", "InstallAPI", "Refactoring"):
            with self.subTest(component=component):
                files = diagnostic_files(FENV)
                files[0]["filename"] = SEMA.replace("Sema", component)
                files.append({"filename": SEMA})
                self.assertEqual(new_clang_diagnostics(files), {})

    def test_ignores_frontend_output_file_warning_even_with_c_tests(self):
        """llvm/llvm-project#255145 needs a time report output directory."""
        files = diagnostic_files(
            '+def warn_fe_unable_to_open_time_report_file : Warning<"unable to open">,\n'
            '+  InGroup<DiagGroup<"unable-to-open-time-report-file">>;',
            "",
            "Driver/time-report.c",
            "Misc/time-passes.c",
        )
        files[0]["filename"] = SEMA.replace("Sema", "Frontend")
        self.assertEqual(new_clang_diagnostics(files), {})

    def test_skips_other_languages_and_driver_only_tests(self):
        for test in (
            "Sema/foo.m",
            "Sema/foo.mm",
            "Sema/foo.cu",
            "Sema/foo.cl",
            "Sema/foo.hlsl",
            "OpenMP/foo.cpp",
            "Driver/foo.c",
        ):
            with self.subTest(test=test):
                self.assertEqual(
                    new_clang_diagnostics(diagnostic_files(FENV, "", test)), {}
                )

    def test_skips_language_specific_names_even_in_mixed_pr(self):
        files = diagnostic_files(
            PURE + "\n" + FENV.replace("warn_fenv", "warn_objc"),
            GROUP.replace("invalid-pure-attribute", "cuda-pure-attribute"),
            "Sema/mixed.cpp",
        )
        self.assertEqual(new_clang_diagnostics(files), {})

    def test_rejects_globs_check_lists_and_warning_controls(self):
        for flag in (
            "*",
            "foo,bar",
            "foo bar",
            "-Wflag",
            "error",
            "no-foo",
            "everything",
        ):
            with self.subTest(flag=flag):
                self.assertEqual(
                    new_clang_diagnostics(
                        diagnostic_files(FENV.replace("fenv-access", flag))
                    ),
                    {},
                )


class TestExistingGroups(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        groups = self.root / GROUPS_TD
        groups.parent.mkdir(parents=True)
        groups.write_text("""// def NotReal : DiagGroup<"comment">;
def LifetimeSafetyInvalidation
    : DiagGroup<"lifetime-safety-experimental-invalidation"> {
  let Documentation = [{ def Fake : DiagGroup<"example">; }];
}
def Existing : DiagGroup<"c++26-extra", [Other]>;
def : DiagGroup<"empty">;
""")
        self.groups = load_diagnostic_groups(self.root)

    def test_resolves_pinned_names_without_guessing(self):
        self.assertEqual(
            self.groups,
            {
                "LifetimeSafetyInvalidation": "lifetime-safety-experimental-invalidation",
                "Existing": "c++26-extra",
            },
        )
        files = diagnostic_files("""+def warn_a : Warning<"first">,
+   InGroup<LifetimeSafetyInvalidation>;
+def warn_b : Warning<"second">, InGroup<Existing>;
+def warn_c : Warning<"third">, InGroup<Existing>;
+def warn_d : Warning<"unknown">, InGroup<NotInCheckout>;
+def note_a : Note<"fourth">, InGroup<Existing>;""")
        self.assertEqual(
            new_clang_diagnostics(files, self.groups),
            {
                "lifetime-safety-experimental-invalidation": "cpp",
                "c++26-extra": "cpp",
            },
        )

    def test_diff_wins_over_pinned_definition(self):
        files = diagnostic_files(
            '+def warn_new : Warning<"new">, InGroup<Existing>;',
            '-def Existing : DiagGroup<"c++26-extra">;\n+def Existing : DiagGroup<"new-name">;',
        )
        self.assertEqual(new_clang_diagnostics(files, self.groups), {"new-name": "cpp"})

    def test_context_resolves_an_existing_group_without_checkout(self):
        files = diagnostic_files(
            '+def warn_new : Warning<"new">, InGroup<Existing>;',
            ' def Existing : DiagGroup<"existing">;\n+def Alias : DiagGroup<"alias", [Existing]>;',
        )
        self.assertEqual(new_clang_diagnostics(files), {"existing": "cpp"})

    def test_ignores_edited_moved_or_regrouped_diagnostics(self):
        for kinds in (
            """-def warn_x : Warning<"old">, InGroup<Existing>;
+def warn_x : Warning<"edited">, InGroup<Existing>;""",
            """ def warn_x : Warning<
-  "old">,
+  "new">,
   InGroup<Existing>;""",
            """-def warn_x : Warning<
@@ -50,0 +51,2 @@
+def warn_x : Warning<"moved">,
+  InGroup<Existing>;""",
            """ def warn_x : Warning<"old">,
-  InGroup<Other>;
+  InGroup<Existing>;""",
            """+def note_x : Note<"note">, InGroup<Existing>;
+def err_x : Error<"error">, InGroup<Existing>;
+def warn_no_group : Warning<"warning">;""",
        ):
            with self.subTest(kinds=kinds):
                self.assertEqual(
                    new_clang_diagnostics(diagnostic_files(kinds), self.groups), {}
                )


if __name__ == "__main__":
    unittest.main()

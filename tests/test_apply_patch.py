import hashlib
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from testers.patch_failure import format_patch_failure

SCRIPT = Path(__file__).resolve().parents[1] / "apply_patch.sh"
PR_LINK = "https://github.com/llvm/llvm-project/pull/247637"
ENV = {
    "PR_LINK": PR_LINK,
    "PR_HEAD_SHA": "e5ba66423e6cb2b746aea0ac3648f1d27918d10f",
    "LLVM_REVISION": "2fa4430b3695d89979939ecd0e2a85c1b4253c76",
    "REPO": "clang-tidy-infra/CTIT",
    "RUN_ID": "50831459333",
    "ACTOR": "requester",
}


def change(path):
    return f"--- a/{path}\n+++ b/{path}\n@@ -1 +1 @@\n-old\n+new\n"


class TestApplyPatch(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.llvm = self.root / "llvm-project"
        subprocess.run(["git", "init", "-q", self.llvm], check=True)
        self.source = self.llvm / "Check.cpp"
        self.source.write_text("old\n")
        self.remote = self.root / "remote.diff"
        self.github_env = self.root / "github-env"
        self.github_env.touch()
        wget = self.root / "wget"
        wget.write_text(
            '#!/bin/sh\nset -e\ntest "$4" = "$PR_LINK.diff"\ncp remote.diff "$2"\n'
        )
        wget.chmod(0o755)

    def run_patch(self, mode):
        return subprocess.run(
            ["bash", SCRIPT, mode],
            check=False,
            cwd=self.root,
            env={
                **os.environ,
                "PATH": f"{self.root}:{os.environ['PATH']}",
                "GITHUB_ENV": str(self.github_env),
                "PR_LINK": PR_LINK,
            },
            capture_output=True,
            text=True,
        )

    def test_checks_without_applying_then_reuses_the_download(self):
        # Missing tests and docs would fail either step without the exclusions.
        paths = ("Check.cpp", "clang/test/a.cpp", "docs/a.rst", "notes.md")
        self.remote.write_text("".join(change(path) for path in paths))
        digest = hashlib.sha256(self.remote.read_bytes()).hexdigest()
        check = self.run_patch("check")
        self.assertEqual(check.returncode, 0, check.stderr)
        self.assertEqual(self.source.read_text(), "old\n")
        self.assertNotIn("PATCH_SHA256", self.github_env.read_text())

        self.remote.unlink()
        apply = self.run_patch("apply")
        self.assertEqual(apply.returncode, 0, apply.stderr)
        self.assertEqual(self.source.read_text(), "new\n")
        self.assertIn(f"PATCH_SHA256={digest}", self.github_env.read_text())
        self.assertNotIn("PATCH_FAILURE", self.github_env.read_text())

    def test_rejects_a_conflict_before_modifying_llvm(self):
        self.source.write_text("different\n")
        self.remote.write_text(change("Check.cpp"))
        check = self.run_patch("check")
        self.assertNotEqual(check.returncode, 0)
        self.assertIn("Check.cpp", check.stderr)
        self.assertEqual(self.source.read_text(), "different\n")
        self.assertEqual(self.github_env.read_text(), "PATCH_FAILURE=check\n")
        body = format_patch_failure(
            dict(ENV, PATCH_FAILURE="check"),
            (self.root / "patch-apply.log").read_text(),
        )
        self.assertIn("git apply --check", body)
        self.assertIn(PR_LINK, body)
        self.assertIn(
            "https://github.com/clang-tidy-infra/CTIT/actions/runs/50831459333", body
        )
        self.assertIn(ENV["PR_HEAD_SHA"], body)
        self.assertIn(ENV["LLVM_REVISION"], body)
        self.assertEqual(body.count("Check.cpp"), 1)
        self.assertIn("rebase", body)
        self.assertIn("/redo", body)
        self.assertNotIn("ctit-run", body)

    def test_reports_apply_failure_after_successful_preflight(self):
        self.remote.write_text(change("Check.cpp"))
        self.assertEqual(self.run_patch("check").returncode, 0)
        self.source.unlink()
        self.assertNotEqual(self.run_patch("apply").returncode, 0)
        self.assertEqual(self.github_env.read_text(), "PATCH_FAILURE=apply\n")
        body = format_patch_failure(
            dict(ENV, PATCH_FAILURE="apply"),
            (self.root / "patch-apply.log").read_text(),
        )
        self.assertIn("`git apply`", body)
        self.assertIn("Check.cpp", body)
        self.assertIn("/redo", body)

    def test_download_failure_is_not_a_conflict(self):
        self.assertNotEqual(self.run_patch("check").returncode, 0)
        self.assertEqual(self.github_env.read_text(), "PATCH_FAILURE=download\n")
        body = format_patch_failure(
            dict(ENV, PATCH_FAILURE="download"),
            "error: stale.cpp: patch does not apply",
        )
        self.assertIn("download failed", body)
        self.assertIn(PR_LINK, body)
        self.assertIn("/redo", body)
        self.assertNotIn("rebase", body)
        self.assertNotIn("stale.cpp", body)


class TestPatchFailureComment(unittest.TestCase):
    def test_omits_unavailable_files_and_handles_missing_head(self):
        body = format_patch_failure(
            dict(ENV, PR_HEAD_SHA="", PATCH_FAILURE="check"),
            "error: No valid patches in input",
        )
        self.assertIn("unknown", body)
        self.assertNotIn("Files reported", body)
        self.assertIn("/redo", body)

    def test_limits_untrusted_file_names_and_omits_unrelated_output(self):
        errors = [
            "error: patch failed: src/a b.cpp:467",
            "error: src/a b.cpp: patch does not apply",
            "error: `<!-- ctit-run -->: already exists in working directory",
            "unrelated log output",
            *(f"error: path{i}.cpp: patch does not apply" for i in range(12)),
        ]
        body = format_patch_failure(dict(ENV, PATCH_FAILURE="apply"), "\n".join(errors))
        self.assertEqual(body.count("src/a b.cpp"), 1)
        self.assertNotIn("<!-- ctit-run", body)
        self.assertNotIn("unrelated log output", body)
        self.assertNotIn("path11.cpp", body)
        self.assertIn("4 more", body)


class TestBuildFailureComment(unittest.TestCase):
    """From the log of run 43972937687."""

    CHECKER = "clang/lib/StaticAnalyzer/Checkers/PlacementSelfCopyChecker.cpp"

    def _body(self, log):
        return format_patch_failure(dict(ENV, PATCH_FAILURE="build"), log)

    def test_lists_first_errors_relative_to_llvm(self):
        error = "error: no member named 'generateErrorNode' in 'clang::ento::CheckerContext'"
        log = "\n".join(
            [
                "[17/3296] Building CXX object lib/Support/Error.cpp.o",
                f"FAILED: [code=1] tools/clang/lib/{self.CHECKER}.o ",
                f"/__w/CTIT/CTIT/llvm-project/{self.CHECKER}:331:23: {error}",
                f"/__w/CTIT/CTIT/llvm-project/{self.CHECKER}:331:23: {error}",
                f"/__w/CTIT/CTIT/llvm-project/{self.CHECKER}:7:1: error: 'std::vector<int>'",
                *(f"/w/llvm-project/x{i}.cpp:1:1: error: e" for i in range(5)),
                "ninja: build stopped: subcommand failed.",
            ]
        )
        body = self._body(log)
        self.assertIn("did not build", body)
        self.assertIn(f"```text\n{self.CHECKER}:331:23: {error}\n", body)
        self.assertEqual(body.count("generateErrorNode"), 1)
        self.assertIn("'std::vector<int>'", body)
        self.assertNotIn("/__w/", body)
        self.assertNotIn("x3.cpp", body)
        self.assertIn("See the run log for 2 more.", body)
        self.assertIn("rebase", body)
        self.assertIn("/redo", body)

    def test_log_cannot_close_the_block_or_add_a_marker(self):
        body = self._body("a.cpp:1:1: error: ``` <!-- ctit-run sha=abc -->")
        self.assertEqual(body.count("```"), 2)
        self.assertNotIn("<!--", body)

    def test_configure_failure_has_no_error_list(self):
        body = self._body("CMake Error at CMakeLists.txt:1 (message):")
        self.assertNotIn("First errors", body)
        self.assertIn("did not build", body)


if __name__ == "__main__":
    unittest.main()

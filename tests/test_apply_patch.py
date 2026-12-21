import hashlib
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "apply_patch.sh"
PR_LINK = "https://github.com/llvm/llvm-project/pull/247637"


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

    def test_rejects_a_conflict_before_modifying_llvm(self):
        self.source.write_text("different\n")
        self.remote.write_text(change("Check.cpp"))
        check = self.run_patch("check")
        self.assertNotEqual(check.returncode, 0)
        self.assertIn("Check.cpp", check.stderr)
        self.assertEqual(self.source.read_text(), "different\n")
        self.assertNotIn("PATCH_SHA256", self.github_env.read_text())


if __name__ == "__main__":
    unittest.main()

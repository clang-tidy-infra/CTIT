"""Explain a failed LLVM patch or build step in the existing CTIT issue comment."""

from collections.abc import Mapping
import os
from pathlib import Path
import re

MAX_FILES = 10
MAX_ERRORS = 5


def failed_files(errors: str) -> list[str]:
    """Git can name the same path in both a failed hunk and a file error."""
    paths: dict[str, None] = {}
    for line in errors.splitlines():
        match = re.fullmatch(r"error: patch failed: (.+):\d+", line) or re.fullmatch(
            r"error: (.+): (?:patch does not apply|No such file or directory|"
            r"already exists in working directory|does not match index)",
            line,
        )
        if match:
            paths[match[1]] = None
    return list(paths)


def build_errors(log: str) -> list[str]:
    """Return the compiler and linker errors, with paths relative to LLVM."""
    errors: dict[str, None] = {}
    for line in log.splitlines():
        if ": error: " in line:
            errors[re.sub(r"^\S*/llvm-project/", "", line.strip())] = None
    return list(errors)


def format_patch_failure(env: Mapping[str, str], errors: str) -> str:
    stage = env["PATCH_FAILURE"]
    run = f"https://github.com/{env['REPO']}/actions/runs/{env['RUN_ID']}"
    # Only link an LLVM PR, never arbitrary Markdown from the issue body.
    match = re.fullmatch(
        r"(?:https?://)?(?:www\.)?github\.com/llvm/llvm-project/pull/([0-9]+)/?",
        env["PR_LINK"],
    )
    pr = (
        f"[llvm/llvm-project#{match[1]}](https://github.com/llvm/llvm-project/pull/{match[1]})"
        if match
        else "the pull request"
    )
    if stage == "download":
        reason = f"**Patch download failed** for {pr}."
        hint = "Check the PR URL and comment `/redo` to retry the download."
    elif stage == "build":
        reason = (
            f"**clang-tidy did not build** with the patch for {pr} applied to "
            "CTIT's pinned LLVM revision."
        )
        hint = (
            "If the PR builds on its own base, LLVM `main` has changed since. "
            "Please rebase the PR onto LLVM `main`, then comment `/redo` on this "
            "issue."
        )
    else:
        command = "git apply --check" if stage == "check" else "git apply"
        reason = (
            f"**`{command}` failed.** The patch for {pr} did not apply cleanly "
            "to CTIT's pinned LLVM revision."
        )
        hint = (
            "Please rebase the PR onto LLVM `main`, resolve any conflicts, "
            "then comment `/redo` on this issue."
        )

    lines = [
        reason,
        "",
        f"- PR head: `{env.get('PR_HEAD_SHA') or 'unknown'}`",
        f"- LLVM revision: `{env['LLVM_REVISION']}`",
    ]
    if stage == "build" and (messages := build_errors(errors)):
        lines.extend(["", "First errors:", "", "```text"])
        for message in messages[:MAX_ERRORS]:
            # Log text must not close the block or inject a CTIT marker.
            safe = message[:500].replace("```", "'''").replace("<!--", "< !--")
            lines.append(safe)
        lines.append("```")
        if len(messages) > MAX_ERRORS:
            lines.append(f"See the run log for {len(messages) - MAX_ERRORS} more.")
    elif stage != "download" and (paths := failed_files(errors)):
        lines.extend(["", "Files reported by Git:"])
        for path in paths[:MAX_FILES]:
            # A filename must not close the code span or inject a CTIT marker.
            safe = path[:500].replace("`", r"\x60").replace("<", r"\x3c")
            lines.append(f"- `{safe}`")
        if len(paths) > MAX_FILES:
            lines.append(f"- See the run log for {len(paths) - MAX_FILES} more.")
    lines.extend(["", hint, "", f"[Workflow run]({run}) (cc @{env['ACTOR']})"])
    return "\n".join(lines)


if __name__ == "__main__":
    build = os.environ["PATCH_FAILURE"] == "build"
    log = Path("build.log" if build else "patch-apply.log")
    errors = log.read_text(errors="replace") if log.is_file() else ""
    print(format_patch_failure(os.environ, errors))

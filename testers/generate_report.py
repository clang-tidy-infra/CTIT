#!/usr/bin/env python3
import contextlib
import glob
import html
import os
import re
import sys
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import TextIO

from crash_detection.detect_crashes import (
    Crash,
    SEGFAULT_PATTERN,
    find_crashes_in_lines,
    group_by_check,
)
from crash_detection.parse_check_profile import combine_profiles, load_profiles
from crash_detection.post_check_timings import format_change
from testers.config import load_projects
from testers.fixits import BrokenFix, FixitResult, read_results
from testers.toolchain import read_record

DEFAULT_LOG_DIR = "logs"
DEFAULT_OUTPUT_FILE = "issue.md"
MAX_CRASH_EXAMPLES = 3
RESULTS_MARKER = "<!-- ctit-results -->"
# Marks where the diagnostics start, so slim_comment.py can drop them.
DIAGNOSTICS_MARKER = "<!-- ctit-diagnostics -->"
# slim_comment.py puts the AI analysis here, or before the diagnostics without it.
AI_MARKER = "<!-- ctit-ai -->"
MAX_DIFF_LIST_CHARS = 25_000
MAX_ANALYZER_NOTES = 5
MIN_CHECK_TIME_CHANGE = 0.05  # Smaller changes are noise.
MAX_CHECK_TIMES = 10
MAX_FIXITS_CHARS = 8_000
_MACRO_BACKTRACE = ("expanded from macro '", "expanded from here")


@dataclass
class Note:
    file_path: str
    line: int
    message: str
    in_project: bool


@dataclass
class Issue:
    """One clang-tidy diagnostic."""

    file_path: str
    line: int
    col: int
    severity: str
    message: str
    check_name: str
    context: str | None = None
    notes: list[Note] = field(default_factory=list)


@dataclass
class ProjectResult:
    """Aggregated analysis results for a single project."""

    name: str
    warnings_count: int = 0
    errors_count: int = 0
    has_crash: bool = False
    issues: list[Issue] = field(default_factory=list)
    crashes: list[Crash] = field(default_factory=list)
    elapsed_seconds: float | None = None

    @property
    def status_emoji(self) -> str:
        if self.has_crash:
            return "💥"
        if self.errors_count > 0:
            return "❌"
        if self.warnings_count > 0:
            return "⚠️"
        return "✅"

    @property
    def status_text(self) -> str:
        if self.has_crash:
            return "CRASH"
        if self.errors_count > 0:
            return "Fail"
        if self.warnings_count > 0:
            return "Warnings"
        return "Pass"


def get_relative_path(full_path: str, project_name: str) -> str:
    """Returns the path inside the project, or the file name outside of it."""
    return _project_path(full_path, project_name) or os.path.basename(full_path)


def _project_path(full_path: str, project_name: str) -> str | None:
    """Returns the path relative to the project, or None outside of it."""
    markers = [
        f"test_projects/{project_name}/",
        f"test-projects/{project_name}/",
        f"{project_name}/",
    ]
    for marker in markers:
        if marker in full_path:
            return full_path.split(marker, 1)[1]
    return None


def parse_log_file(log_path: str) -> ProjectResult:
    """Parses one project's clang-tidy log."""
    project_name = os.path.basename(log_path).replace(".log", "")
    result = ProjectResult(name=project_name)

    # e.g. /path/to/file.cpp:10:5: warning: message [check-name]
    issue_pattern = re.compile(r"^(.+):(\d+):(\d+): (warning|error): (.+) \[(.+)\]$")
    note_pattern = re.compile(r"^(.+):(\d+):\d+: note: (.+)$")

    # Deduplicate by (file_path, line, col, check_name)
    seen: set[tuple[str, int, int, str]] = set()
    # The diagnostic whose notes are being collected, if any.
    noted: Issue | None = None

    try:
        with open(log_path, errors="replace") as f:
            lines = f.readlines()

        result.crashes = find_crashes_in_lines(lines)
        result.has_crash = bool(result.crashes)

        for i, line in enumerate(lines):
            line = line.strip()

            timing = re.fullmatch(r"CTIT analysis elapsed seconds: (\d+\.\d+)", line)
            if timing:
                result.elapsed_seconds = float(timing.group(1))
                continue

            if SEGFAULT_PATTERN.search(line):
                result.has_crash = True
                continue

            # An unlocated diagnostic starts a new note group, even if not saved.
            if re.match(r"^(?:warning|error|fatal error):", line):
                noted = None
                continue

            note = note_pattern.match(line)
            if note:
                if noted is not None:
                    raw_path, line_num, message = note.groups()
                    path = _project_path(raw_path, project_name)
                    noted.notes.append(
                        Note(
                            file_path=path or raw_path,
                            line=int(line_num),
                            message=message,
                            in_project=path is not None,
                        )
                    )
                continue

            match = issue_pattern.match(line)
            if match:
                noted = None
                raw_path, line_num, col_num, severity, message, check_name = (
                    match.groups()
                )

                rel_path = get_relative_path(raw_path, project_name)

                key = (rel_path, int(line_num), int(col_num), check_name)
                if key in seen:
                    continue
                seen.add(key)

                if severity == "warning":
                    result.warnings_count += 1
                elif severity == "error":
                    result.errors_count += 1

                # clang-tidy prints the source line after the diagnostic.
                context_code = None
                if i + 1 < len(lines):
                    next_line = lines[i + 1].strip()
                    # A rough filter for paths and other noise.
                    if next_line and not next_line.startswith("/"):
                        context_code = next_line

                issue = Issue(
                    file_path=rel_path,
                    line=int(line_num),
                    col=int(col_num),
                    severity=severity,
                    message=message,
                    check_name=check_name,
                    context=context_code,
                )
                result.issues.append(issue)
                noted = issue

    except OSError as e:
        print(f"Error reading {log_path}: {e}", file=sys.stderr)

    return result


def write_summary_table(f: TextIO, results: list[ProjectResult]) -> None:
    """Writes the per-project summary table."""
    f.write("| Project | Status | Warnings | Errors | Crash | Full tidy time (s) |\n")
    f.write("| :--- | :--- | :--- | :--- | :--- | ---: |\n")

    for res in results:
        status_display = f"{res.status_emoji} {res.status_text}"
        crash_mark = "YES" if res.has_crash else "-"
        elapsed = (
            f"{res.elapsed_seconds:.2f}" if res.elapsed_seconds is not None else "—"
        )
        f.write(
            f"| **{res.name}** | {status_display} "
            f"| {res.warnings_count} | {res.errors_count} "
            f"| {crash_mark} | {elapsed} |\n"
        )


@dataclass
class ProjectDiff:
    """Diagnostics one project gained or lost against the baseline."""

    name: str
    baseline_count: int
    pr_count: int
    new: list[Issue]
    removed: list[Issue]


def diff_against_baseline(
    results: list[ProjectResult], baseline_results: list[ProjectResult]
) -> list[ProjectDiff]:
    """Compares the PR run with the baseline run, project by project.

    Diagnostics match on location and check, like the deduplication in
    parse_log_file, so a reworded message is not counted as a difference.
    """

    def by_key(result: ProjectResult | None) -> dict[tuple[str, int, int, str], Issue]:
        if result is None:
            return {}
        return {(i.file_path, i.line, i.col, i.check_name): i for i in result.issues}

    current = {res.name: res for res in results}
    baseline = {res.name: res for res in baseline_results}
    diffs: list[ProjectDiff] = []
    for name in sorted(current.keys() | baseline.keys()):
        before = by_key(baseline.get(name))
        after = by_key(current.get(name))
        diffs.append(
            ProjectDiff(
                name=name,
                baseline_count=len(before),
                pr_count=len(after),
                new=[after[key] for key in sorted(after.keys() - before.keys())],
                removed=[before[key] for key in sorted(before.keys() - after.keys())],
            )
        )
    return diffs


def analyzed_diagnostics(
    results: list[ProjectResult], baseline_results: list[ProjectResult] | None
) -> list[tuple[str, list[tuple[str, Issue]]]]:
    """Returns the (project, diagnostic) pairs the AI judges, in titled groups.

    Without a baseline, that is every diagnostic of the run, in one untitled
    group. With a baseline, it is only what the PR added or removed; a removed
    diagnostic comes from the baseline run.
    """
    if baseline_results is None:
        return [("", [(res.name, issue) for res in results for issue in res.issues])]
    diffs = diff_against_baseline(results, baseline_results)
    return [
        ("New in PR", [(diff.name, issue) for diff in diffs for issue in diff.new]),
        (
            "Removed in PR",
            [(diff.name, issue) for diff in diffs for issue in diff.removed],
        ),
    ]


def _count(number: int, noun: str) -> str:
    return f"{number} {noun}" if number == 1 else f"{number} {noun}s"


def format_issue(issue: Issue, base_url: str | None, project: str | None = None) -> str:
    """Returns the markdown entry for one diagnostic."""
    if base_url:
        link = f"{base_url}/{issue.file_path}#L{issue.line}"
        loc_text = f"[{issue.file_path}:{issue.line}]({link})"
    else:
        loc_text = f"{issue.file_path}:{issue.line}"
    if project:
        loc_text = f"{project}: {loc_text}"

    icon = "🛑" if issue.severity == "error" else "⚠️"
    text = f"#### {icon} {loc_text}\n{issue.message} `[{issue.check_name}]`\n"
    if issue.context:
        text += f"  ```cpp\n  {issue.context}\n  ```\n"
    notes: list[Note] = issue.notes
    omitted = 0
    if issue.check_name.startswith("clang-analyzer-"):
        notes = [n for n in notes if not n.message.startswith(_MACRO_BACKTRACE)]
        omitted = max(0, len(notes) - MAX_ANALYZER_NOTES)
        notes = notes[omitted:]
    return text + format_notes(notes, base_url, omitted)


def write_diff_list(
    f: TextIO,
    title: str,
    entries: list[tuple[str, Issue]],
    project_urls: dict[str, str],
) -> None:
    """Writes a collapsed list of (project, diagnostic) entries."""
    if not entries:
        return
    f.write(
        f"<details>\n<summary><strong>{title} ({len(entries)})</strong></summary>\n\n"
    )
    written = 0
    for shown, (project, issue) in enumerate(entries):
        text = format_issue(issue, project_urls.get(project), project)
        if written + len(text) > MAX_DIFF_LIST_CHARS:
            f.write(
                f"\n_...and {len(entries) - shown} more. The full report in the "
                "workflow artifacts lists every diagnostic of both runs._\n"
            )
            break
        f.write(text)
        written += len(text)
    f.write("\n</details>\n\n")


def _time_changed(before: float | None, after: float | None) -> bool:
    if before is None or after is None:
        return True
    return abs(after - before) > before * MIN_CHECK_TIME_CHANGE


def write_check_times(
    f: TextIO, baseline: dict[str, float], current: dict[str, float]
) -> None:
    """Writes the checks whose wall time changed, biggest change first."""
    if not baseline or not current:
        return
    checks = sorted(
        (
            check
            for check in baseline.keys() | current.keys()
            if _time_changed(baseline.get(check), current.get(check))
        ),
        key=lambda check: (
            -abs(current.get(check, 0.0) - baseline.get(check, 0.0)),
            check,
        ),
    )
    if not checks:
        return
    f.write("### Check time\n\n")
    f.write("Wall time summed over all projects.\n\n")
    f.write("| Check | Baseline (s) | PR (s) | Change |\n")
    f.write("| :--- | ---: | ---: | ---: |\n")
    for check in checks[:MAX_CHECK_TIMES]:
        before, after = baseline.get(check), current.get(check)
        f.write(
            f"| `{check}` | {'-' if before is None else f'{before:.2f}'} "
            f"| {'-' if after is None else f'{after:.2f}'} "
            f"| {format_change(before, after)} |\n"
        )
    if len(checks) > MAX_CHECK_TIMES:
        f.write(f"\n_...and {_count(len(checks) - MAX_CHECK_TIMES, 'more check')}._\n")
    f.write("\n")


def write_crash_changes(
    f: TextIO, results: list[ProjectResult], baseline_results: list[ProjectResult]
) -> None:
    """Writes the projects that crash in only one of the two runs."""
    crashed = {res.name for res in results if res.has_crash}
    crashed_before = {res.name for res in baseline_results if res.has_crash}
    for label, names in (
        ("**Crash appeared in PR:**", crashed - crashed_before),
        ("**Crash gone in PR:**", crashed_before - crashed),
    ):
        if names:
            f.write(f"{label} {', '.join(sorted(names))}\n\n")


def write_baseline_comparison(
    f: TextIO,
    results: list[ProjectResult],
    baseline_results: list[ProjectResult],
    project_urls: dict[str, str],
) -> None:
    """Writes the changes against the baseline: crashes, counts, then the lists."""
    diffs = diff_against_baseline(results, baseline_results)
    changed = [diff for diff in diffs if diff.new or diff.removed]
    unchanged = [
        diff for diff in diffs if not (diff.new or diff.removed) and diff.pr_count
    ]
    total_pr = sum(diff.pr_count for diff in diffs)

    f.write("## Changes against baseline\n\n")
    write_crash_changes(f, results, baseline_results)
    if not changed:
        if total_pr:
            f.write(
                f"No diagnostic changes: both runs report the same "
                f"{_count(total_pr, 'diagnostic')}.\n\n"
            )
        else:
            f.write("No diagnostic changes: neither run reports any diagnostics.\n\n")
        f.write(f"{AI_MARKER}\n\n")
        return

    f.write("| Project | Baseline | PR | New | Removed |\n")
    f.write("| :--- | ---: | ---: | ---: | ---: |\n")
    f.writelines(
        f"| **{diff.name}** | {diff.baseline_count} | {diff.pr_count} "
        f"| {len(diff.new)} | {len(diff.removed)} |\n"
        for diff in changed
    )
    f.write(
        f"| **Total** | {sum(diff.baseline_count for diff in diffs)} | {total_pr} "
        f"| {sum(len(diff.new) for diff in diffs)} "
        f"| {sum(len(diff.removed) for diff in diffs)} |\n\n"
    )
    if unchanged:
        same = sum(diff.pr_count for diff in unchanged)
        f.write(
            f"{_count(same, 'diagnostic')} in "
            f"{_count(len(unchanged), 'other project')} did not change.\n\n"
        )

    f.write(f"{AI_MARKER}\n\n")
    write_diff_list(
        f, "New in PR", [(d.name, i) for d in changed for i in d.new], project_urls
    )
    write_diff_list(
        f,
        "Removed in PR",
        [(d.name, i) for d in changed for i in d.removed],
        project_urls,
    )


def format_broken_fix(
    fix: BrokenFix, project: str, project_urls: dict[str, str]
) -> str:
    location = f"{fix.file}:{fix.line}"
    if project in project_urls and not os.path.isabs(fix.file):
        location = f"[{location}]({project_urls[project]}/{fix.file}#L{fix.line})"
    sources = f"`{fix.source}`"
    if fix.sources > 1:
        sources += f" and {_count(fix.sources - 1, 'other file')}"
    return (
        f"**{project}**: {location}\n"
        f"{html.escape(fix.message, quote=False)} `[{','.join(fix.checks)}]`\n"
        f"Compiling {sources}\n"
        f"````diff\n{fix.diff}\n````\n\n"
    )


def write_fixits(
    f: TextIO, fixits: dict[str, FixitResult], project_urls: dict[str, str]
) -> None:
    fixes = sum(result.fixes for result in fixits.values())
    if not fixes:
        return
    unapplied = sum(result.unapplied for result in fixits.values())
    unchecked = sum(result.unchecked for result in fixits.values())
    broken = [(project, fix) for project in fixits for fix in fixits[project].broken]

    if broken:
        f.write(f"Fix-its broke the code in {_count(len(broken), 'place')}.\n\n")
    if unapplied:
        f.write(f"Fix-its failed to apply in {_count(unapplied, 'file')}.\n\n")
    if unchecked:
        f.write(f"Fix-its could not be checked in {_count(unchecked, 'file')}.\n\n")
    if not (broken or unapplied or unchecked):
        applied = "1 fix-it" if fixes == 1 else f"All {fixes} fix-its"
        f.write(f"{applied} applied, code compiles.\n\n")
    if not broken:
        return

    with collapsed(f, "Examples"):
        written = 0
        for shown, (project, fix) in enumerate(broken):
            text = format_broken_fix(fix, project, project_urls)
            if shown and written + len(text) > MAX_FIXITS_CHARS:
                f.write(
                    f"\n_...and {len(broken) - shown} more, see `*.fixits.json` in "
                    "the workflow artifacts._\n"
                )
                break
            f.write(text)
            written += len(text)


def write_project_details(
    f: TextIO, result: ProjectResult, project_urls: dict[str, str]
) -> None:
    """Writes the detailed breakdown of issues for a single project."""
    if not result.issues and not result.has_crash:
        return

    if result.crashes:
        crash_text = f"{len(result.crashes)} crashes"
    else:
        # A segfault without a stack dump leaves no count.
        crash_text = "crashed" if result.has_crash else "0 crashes"
    summary_text = (
        f"{result.name} Details ({result.warnings_count} warnings, "
        f"{result.errors_count} errors, {crash_text})"
    )
    f.write(f"\n<details>\n<summary><strong>{summary_text}</strong></summary>\n\n")

    if result.has_crash:
        write_crash_details(f, result)

    base_url = project_urls.get(result.name)
    f.writelines(format_issue(issue, base_url) for issue in result.issues)

    f.write("\n</details>\n")


def format_notes(notes: list[Note], base_url: str | None, omitted: int = 0) -> str:
    """Returns the notes of a diagnostic as a numbered list.

    omitted earlier notes are left out; the list keeps their numbering.
    """
    if not notes:
        return ""
    lines = ["Notes:\n"]
    if omitted:
        lines.append(f"_{_count(omitted, 'earlier note')} omitted, see the log._\n\n")
    for number, note in enumerate(notes, omitted + 1):
        location = f"{note.file_path}:{note.line}"
        if note.in_project and base_url:
            location = f"[{location}]({base_url}/{note.file_path}#L{note.line})"
        else:
            location = f"`{location}`"
        message = html.escape(note.message, quote=False)
        lines.append(f"{number}. {location} {message}\n")
    return "".join(lines)


def write_crash_details(f: TextIO, result: ProjectResult) -> None:
    """Writes a stack dump excerpt per crashing check."""
    if not result.crashes:
        f.write("_Crashed, but the log has no stack dump._\n\n")
        return

    grouped = sorted(
        group_by_check(result.crashes).items(), key=lambda item: -len(item[1])
    )

    for check, crashes in grouped[:MAX_CRASH_EXAMPLES]:
        f.write(f"**`{check}`** - {len(crashes)} crash(es), first occurrence:\n\n")
        f.write("```\n")
        f.writelines(line.rstrip("\n") + "\n" for line in crashes[0].lines)
        f.write("```\n\n")

    remaining = len(grouped) - MAX_CRASH_EXAMPLES
    if remaining > 0:
        f.write(
            f"_...and {remaining} more crashing check(s); "
            "see the full logs in the workflow artifacts._\n\n"
        )


def write_diagnostics(
    f: TextIO, results: list[ProjectResult], project_urls: dict[str, str]
) -> None:
    """Writes the collapsed diagnostics of every project that has any."""
    for res in results:
        write_project_details(f, res, project_urls)


def has_diagnostics(results: list[ProjectResult]) -> bool:
    return any(res.issues or res.has_crash for res in results)


@contextlib.contextmanager
def collapsed(f: TextIO, title: str) -> Iterator[None]:
    """Puts everything written in the ``with`` block into a closed <details>."""
    f.write(f"<details>\n<summary><strong>{title}</strong></summary>\n\n")
    yield
    f.write("\n</details>\n\n")


def write_ai_report_template(
    f: TextIO,
    results: list[ProjectResult],
    project_urls: dict[str, str],
    baseline_results: list[ProjectResult] | None = None,
) -> None:
    """Writes a pre-filled FP-analysis table for the AI to complete in place.

    One row per warning; the AI replaces the TBD cells in Verdict and Rationale
    and the TBD counts in the Summary line under each table. Other columns must
    stay untouched.
    With a baseline, only the new and the removed warnings get rows, in a table
    each, numbered on from one table to the next.
    """
    f.write("### AI FP Analysis\n\n")

    groups = [
        (title, rows)
        for title, rows in analyzed_diagnostics(results, baseline_results)
        if rows
    ]
    n = 0
    for title, rows in groups:
        if title:
            f.write(f"#### {title}\n\n")
        f.write("| # | Project | Verdict | Rationale | Location |\n")
        f.write("| :--- | :--- | :--- | :--- | :--- |\n")
        for project, issue in rows:
            n += 1
            base_url = project_urls.get(project)
            if base_url:
                link = f"{base_url}/{issue.file_path}#L{issue.line}"
                loc_text = f"[{issue.file_path}:{issue.line}]({link})"
            else:
                loc_text = f"{issue.file_path}:{issue.line}"
            f.write(f"| {n} | {project} | TBD | TBD | {loc_text} |\n")
        f.write(
            f"\n**Summary**: TBD True Positives, TBD False Positives, "
            f"TBD Uncertain out of {len(rows)} total warnings.\n\n"
        )

    if n == 0:
        f.write("_No warnings to analyze._\n")


def generate_markdown(
    results: list[ProjectResult],
    output_path: str,
    project_urls: dict[str, str] | None = None,
    baseline_results: list[ProjectResult] | None = None,
    baseline_revision: str | None = None,
    toolchain: dict[str, str] | None = None,
    check_times: tuple[dict[str, float], dict[str, float]] | None = None,
    fixits: dict[str, FixitResult] | None = None,
) -> None:
    """Writes the human-facing warnings report (issue.md).

    *check_times* holds the baseline and the PR wall time of each check.
    """
    if project_urls is None:
        project_urls = {}

    try:
        with open(output_path, "w") as f:
            if toolchain:
                f.write(
                    f"Toolchain profile: `{toolchain['name']}` "
                    f"({toolchain['stdlib']}, key `{toolchain['key']}`)\n\n"
                )
            revision = (
                f"Baseline LLVM revision: `{baseline_revision}`\n\n"
                if baseline_revision
                else ""
            )
            if baseline_revision and baseline_results is None:
                f.write("Check unavailable in baseline; baseline analysis skipped.\n\n")
            if baseline_results is None:
                f.write("### Clang-Tidy Integration Test Results\n\n")
                write_summary_table(f, results)
                f.write("\n")
                write_fixits(f, fixits or {}, project_urls)
                f.write(revision)
                f.write(f"---\n{DIAGNOSTICS_MARKER}\n")
                write_diagnostics(f, results, project_urls)
            else:
                # Only the changes are shown open, everything else is collapsed.
                write_baseline_comparison(f, results, baseline_results, project_urls)
                if check_times:
                    write_check_times(f, *check_times)
                f.write(f"{RESULTS_MARKER}\n\n")
                with collapsed(f, "PR results"):
                    write_summary_table(f, results)
                with collapsed(f, "Baseline results"):
                    f.write(revision)
                    write_summary_table(f, baseline_results)
                f.write(f"{DIAGNOSTICS_MARKER}\n\n")
                if has_diagnostics(results):
                    with collapsed(f, "PR diagnostics"):
                        write_diagnostics(f, results, project_urls)
                if has_diagnostics(baseline_results):
                    with collapsed(f, "Baseline diagnostics"):
                        write_diagnostics(f, baseline_results, project_urls)
        print(f"Report generated: {output_path}")
    except OSError as e:
        print(f"Error writing report to {output_path}: {e}", file=sys.stderr)


def _load_results(log_dir: str) -> tuple[list[ProjectResult], dict[str, str]]:
    if not os.path.exists(log_dir):
        print(f"Log directory '{log_dir}' not found.", file=sys.stderr)
        sys.exit(1)

    log_files = [
        p
        for p in glob.glob(os.path.join(log_dir, "*.log"))
        if os.path.basename(p) != "progress.log"
    ]
    if not log_files:
        print(f"No log files found in '{log_dir}'.", file=sys.stderr)
        sys.exit(0)

    try:
        projects = load_projects()
        project_urls = {p.name: p.browse_url for p in projects}
    except (OSError, KeyError):
        project_urls = {}

    results = [parse_log_file(log) for log in log_files]
    results.sort(key=lambda x: x.name)
    return results, project_urls


def generate_report(
    log_dir: str,
    output: str,
    baseline_log_dir: str | None = None,
    baseline_revision: str | None = None,
) -> None:
    results, project_urls = _load_results(log_dir)
    baseline_results = None
    check_times = None
    if baseline_log_dir is not None:
        baseline_results, _ = _load_results(baseline_log_dir)
        check_times = (
            combine_profiles(load_profiles(baseline_log_dir)),
            combine_profiles(load_profiles(log_dir)),
        )
    generate_markdown(
        results,
        output,
        project_urls,
        baseline_results,
        baseline_revision,
        read_record(log_dir),
        check_times,
        read_results(log_dir),
    )


def generate_template(
    log_dir: str, output: str, baseline_log_dir: str | None = None
) -> None:
    """Writes the pre-filled FP-analysis template for the AI to complete."""
    results, project_urls = _load_results(log_dir)
    baseline_results = None
    if baseline_log_dir is not None:
        baseline_results, _ = _load_results(baseline_log_dir)
    try:
        with open(output, "w") as f:
            write_ai_report_template(f, results, project_urls, baseline_results)
        print(f"FP-analysis template generated: {output}")
    except OSError as e:
        print(f"Error writing template to {output}: {e}", file=sys.stderr)

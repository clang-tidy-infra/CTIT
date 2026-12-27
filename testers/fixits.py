"""Check that the test projects still compile after applying clang-tidy fix-its."""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import tempfile
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict, dataclass, field
from difflib import SequenceMatcher
from functools import partial
from pathlib import Path
from typing import Any

APPLY_TOOL = "clang-apply-replacements"
RESULT_SUFFIX = ".fixits.json"
MAX_DIFF_LINES = 30
CONTEXT_LINES = 3
_ERROR_RE = re.compile(r"^(.+?):(\d+):\d+: (?:fatal )?error: (.+)$", re.MULTILINE)


@dataclass
class BrokenFix:
    file: str
    line: int  # In the original file.
    message: str
    checks: list[str]
    diff: str
    source: str  # The first source file that fails to compile.
    sources: int = 1  # How many fail with this error.


@dataclass
class FixitResult:
    fixes: int = 0
    sources: int = 0
    unapplied: int = 0  # Source files whose fixes failed to apply.
    unchecked: int = 0  # Source files not checked for another reason.
    broken: list[BrokenFix] = field(default_factory=list)


@dataclass
class _SourceResult:
    fixes: set[tuple[str, int, str]] = field(default_factory=set)
    unapplied: bool = False
    unchecked: bool = False
    broken: list[BrokenFix] = field(default_factory=list)


@dataclass
class _FixedFile:
    copy: Path
    fixes: list[tuple[int, str]] = field(default_factory=list)  # (offset, check)


@dataclass
class _Change:
    """Adjacent changed lines; the line numbers are 0-based."""

    file: str
    start: int  # In the fixed file.
    end: int
    checks: set[str]
    diff: list[str]

    def distance(self, line: int) -> int:
        return max(self.start - line, line - self.end + 1, 0)

    def diff_around(self, line: int) -> str:
        """Return the diff, cut to the lines around *line* if it is long."""
        if len(self.diff) <= MAX_DIFF_LINES:
            return "\n".join(self.diff)
        from_end = self.end + CONTEXT_LINES - line
        first = len(self.diff) - from_end - MAX_DIFF_LINES // 2
        first = min(max(first, 1), len(self.diff) - MAX_DIFF_LINES)
        return "\n".join(
            [self.diff[0], "...", *self.diff[first : first + MAX_DIFF_LINES]]
        )


class _CannotApply(Exception):
    pass


class _CannotCheck(Exception):
    pass


def find_apply_tool(clang_tidy_bin: str) -> str | None:
    """Prefer the tool built together with clang-tidy."""
    clang_tidy = os.path.realpath(shutil.which(clang_tidy_bin) or clang_tidy_bin)
    return shutil.which(APPLY_TOOL, path=os.path.dirname(clang_tidy)) or shutil.which(
        APPLY_TOOL
    )


def write_result(log_dir: str, project: str, result: FixitResult | None) -> None:
    """Write the result, or remove the one of an earlier run if there is none."""
    path = Path(log_dir, project + RESULT_SUFFIX)
    if result is None:
        path.unlink(missing_ok=True)
    else:
        path.write_text(json.dumps(asdict(result), indent=2) + "\n")


def read_results(log_dir: str) -> dict[str, FixitResult]:
    results = {}
    for path in sorted(Path(log_dir).glob("*" + RESULT_SUFFIX)):
        data = json.loads(path.read_text())
        data["broken"] = [BrokenFix(**fix) for fix in data["broken"]]
        results[path.name.removesuffix(RESULT_SUFFIX)] = FixitResult(**data)
    return results


def _load_compile_commands(build_dir: str) -> dict[str, dict[str, str]]:
    """Return the first compile command of each source file."""
    path = Path(build_dir, "compile_commands.json")
    entries = json.loads(path.read_text()) if path.is_file() else []
    commands: dict[str, dict[str, str]] = {}
    for entry in entries:
        file = os.path.normpath(os.path.join(entry["directory"], entry["file"]))
        commands.setdefault(file, entry)
    return commands


def _load_fixes(path: Path) -> tuple[str, list[dict[str, Any]]]:
    """Return the source file and the diagnostics clang-tidy -fix would fix."""
    # Not at the top: scripts that never check fix-its run without PyYAML.
    import yaml  # type: ignore[import-untyped]

    loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
    try:
        data = yaml.load(path.read_bytes(), Loader=loader)
    except yaml.YAMLError as error:
        raise _CannotCheck from error
    if not data:
        return "", []
    diagnostics = data["Diagnostics"]
    if any(d["DiagnosticName"] == "clang-diagnostic-error" for d in diagnostics):
        return data["MainSourceFile"], []
    for diagnostic in diagnostics:
        # clang-apply-replacements would apply the fixes of notes too.
        diagnostic.pop("Notes", None)
    return data["MainSourceFile"], [
        d for d in diagnostics if d["DiagnosticMessage"]["Replacements"]
    ]


def _apply_fixes(
    diagnostics: list[dict[str, Any]], work_dir: Path, apply_tool: str
) -> dict[str, _FixedFile]:
    """Apply the fixes to copies of the files, returned by original path."""
    files: dict[str, _FixedFile] = {}
    for diagnostic in diagnostics:
        for replacement in diagnostic["DiagnosticMessage"]["Replacements"]:
            file = os.path.normpath(
                os.path.join(diagnostic["BuildDirectory"], replacement["FilePath"])
            )
            if file not in files:
                copy = work_dir / f"{len(files)}-{os.path.basename(file)}"
                shutil.copyfile(file, copy)
                files[file] = _FixedFile(copy)
            files[file].fixes.append(
                (replacement["Offset"], diagnostic["DiagnosticName"])
            )
            replacement["FilePath"] = str(files[file].copy)

    fixes_dir = work_dir / "fixes"
    fixes_dir.mkdir()
    # JSON is valid YAML.
    fixes = json.dumps(
        {"MainSourceFile": "", "Diagnostics": diagnostics}, ensure_ascii=False
    )
    (fixes_dir / "fixes.yaml").write_text(fixes, encoding="utf-8")
    applied = subprocess.run(
        [apply_tool, "-ignore-insert-conflict", str(fixes_dir)],
        capture_output=True,
        check=False,
    )
    if applied.returncode != 0:
        raise _CannotApply
    return files


def _compile(entry: dict[str, str], *extra_args: str) -> str | None:
    """Return the compiler output if the file does not compile."""
    result = subprocess.run(
        # -w: a new warning under -Werror is not a broken fix.
        [*shlex.split(entry["command"]), "-fsyntax-only", "-w"]
        + ["-fno-color-diagnostics", *extra_args],
        cwd=entry["directory"],
        capture_output=True,
        text=True,
        errors="replace",
        check=False,
    )
    return result.stderr if result.returncode != 0 else None


def _compile_fixed(
    entry: dict[str, str], files: dict[str, _FixedFile], work_dir: Path
) -> str | None:
    """Compile with an overlay that puts the fixed copies in place of the files."""
    overlay = {
        "version": 0,
        "use-external-names": False,
        "roots": [
            {"type": "file", "name": file, "external-contents": str(fixed.copy)}
            for file, fixed in files.items()
        ],
    }
    path = work_dir / "overlay.json"
    path.write_text(json.dumps(overlay), encoding="utf-8")
    return _compile(entry, "-ivfsoverlay", str(path))


def _compare(file: str, fixed: _FixedFile) -> tuple[list[_Change], list[int]]:
    """Return the changes and the original line of each line of the fixed file."""
    original = Path(file).read_bytes()
    old = original.decode(errors="replace").split("\n")
    new = fixed.copy.read_text(errors="replace").split("\n")
    fixes = [(original.count(b"\n", 0, offset), check) for offset, check in fixed.fixes]

    changes = []
    original_lines = []
    opcodes = SequenceMatcher(None, old, new).get_opcodes()
    for tag, old_start, old_end, start, end in opcodes:
        last = max(old_end - 1, old_start)
        original_lines += [min(old_start + i, last) for i in range(end - start)]
        if tag == "equal":
            continue
        context_start = max(old_start - CONTEXT_LINES, 0)
        diff = [
            f"@@ {os.path.basename(file)}:{old_start + 1} @@",
            *(" " + line for line in old[context_start:old_start]),
            *("-" + line for line in old[old_start:old_end]),
            *("+" + line for line in new[start:end]),
            *(" " + line for line in old[old_end : old_end + CONTEXT_LINES]),
        ]
        checks = {check for line, check in fixes if old_start - 1 <= line <= old_end}
        changes.append(_Change(file, start, end, checks, diff))
    return changes, original_lines


def _find_broken_fixes(
    errors: str, directory: str, files: dict[str, _FixedFile], source: str
) -> list[BrokenFix]:
    """Return the first error at each change, and the first one elsewhere."""
    changes: list[_Change] = []
    original_lines: dict[str, list[int]] = {}
    for file, fixed in files.items():
        file_changes, original_lines[file] = _compare(file, fixed)
        changes += file_changes
    if not changes:
        return []

    broken: dict[int, BrokenFix] = {}
    for name, line_number, message in _ERROR_RE.findall(errors):
        file = os.path.normpath(os.path.join(directory, name))
        line = int(line_number) - 1
        change = min(changes, key=lambda c: (c.file != file, c.distance(line)))
        if change.file == file and change.distance(line) <= CONTEXT_LINES:
            place, checks = changes.index(change), change.checks
        else:
            # Any fix may be the cause, the closest one is only a guess.
            place, checks = -1, set().union(*(c.checks for c in changes))
        if place in broken:
            continue
        diff = change.diff_around(line)
        if file in original_lines:
            line = original_lines[file][line]
        broken[place] = BrokenFix(file, line + 1, message, sorted(checks), diff, source)
    return list(broken.values())


def _check_source(
    fixes_file: Path, commands: dict[str, dict[str, str]], apply_tool: str
) -> _SourceResult:
    result = _SourceResult()
    try:
        source, diagnostics = _load_fixes(fixes_file)
        if not diagnostics:
            return result
        messages = [(d["DiagnosticMessage"], d["DiagnosticName"]) for d in diagnostics]
        result.fixes = {
            (m["FilePath"], m["FileOffset"], check) for m, check in messages
        }
        entry = commands.get(os.path.normpath(source))
        if entry is None:
            raise _CannotCheck("no compile command")
        with tempfile.TemporaryDirectory() as tmp_dir:
            work_dir = Path(tmp_dir)
            files = _apply_fixes(diagnostics, work_dir, apply_tool)
            errors = _compile_fixed(entry, files, work_dir)
            if errors is None:
                return result
            if _compile(entry) is not None:
                raise _CannotCheck("does not compile without the fixes either")
            result.broken = _find_broken_fixes(
                errors, entry["directory"], files, source
            )
            if not result.broken:
                raise _CannotCheck("the compiler failed without an error")
    except _CannotApply:
        result.unapplied = True
    except (_CannotCheck, OSError):
        result.unchecked = True
    return result


def check_fixits(
    fixes_dir: str, build_dir: str, source_dir: str, apply_tool: str
) -> FixitResult:
    """Check each source file with only its own fixes, like clang-tidy -fix."""
    commands = _load_compile_commands(build_dir)
    jobs = int(os.environ.get("CTIT_JOBS") or os.cpu_count() or 1)
    check = partial(_check_source, commands=commands, apply_tool=apply_tool)
    # Processes, since parsing the fixes in threads would hold the GIL.
    with ProcessPoolExecutor(jobs) as executor:
        results = list(executor.map(check, Path(fixes_dir).glob("*.yaml"), chunksize=4))

    # A broken fix in a header fails in every source file that includes it.
    broken: dict[tuple[str, int, str], BrokenFix] = {}
    for fix in sorted((f for r in results for f in r.broken), key=lambda f: f.source):
        fix.file = fix.file.removeprefix(source_dir + "/")
        fix.source = fix.source.removeprefix(source_dir + "/")
        key = (fix.file, fix.line, fix.message)
        if key in broken:
            broken[key].sources += 1
        else:
            broken[key] = fix
    return FixitResult(
        fixes=len(set().union(*(r.fixes for r in results))),
        sources=sum(bool(r.fixes) or r.unchecked for r in results),
        unapplied=sum(r.unapplied for r in results),
        unchecked=sum(r.unchecked for r in results),
        broken=[broken[key] for key in sorted(broken)],
    )

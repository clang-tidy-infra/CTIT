"""Find new C and C++ frontend warning flags in LLVM pull request files."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Any, TypeAlias

PullFile: TypeAlias = dict[str, Any]  # one entry of GET /pulls/{n}/files
_BASIC = "clang/include/clang/Basic/"
GROUPS_TD = _BASIC + "DiagnosticGroups.td"
_FRONTEND = re.compile(
    re.escape(_BASIC)
    + r"Diagnostic(?:AST|Comment|Common|Frontend|Lex|Parse|Sema|Serialization)Kinds\.td"
)

# Keep simple flag literals (including c++), but hide punctuation and examples
# inside messages, comments and TableGen code blocks such as Documentation.
_FLAG = r'"(?!no-|(?:error|warning|remark|unknown|everything)")[a-zA-Z][a-zA-Z0-9+_-]*"'
_NON_CODE = re.compile(
    r'//[^\n]*|/\*.*?(?:\*/|\Z)|\[\{.*?(?:\}\]|\Z)|"(?:\\.|[^"\\\n])*"', re.DOTALL
)
_GROUP = re.compile(rf"\bdef\s+(\w+)\s*:\s*DiagGroup\s*<\s*({_FLAG})")
_SPELLING = re.compile(rf"\bDiagGroup\s*<\s*({_FLAG})")
_WARNING = re.compile(
    r"\bdef\s+(\w+)\s*:\s*(?:Warning|ExtWarn|Extension)\s*<[^;{}]*?"
    rf"\bInGroup\s*<\s*(?:(\w+)\s*>|DiagGroup\s*<\s*({_FLAG})\s*[,>])"
)
_OTHER_LANGUAGE = re.compile(
    r"objc|opencl|openmp|openacc|cuda|hlsl|sycl|(?:^|[-_/])(?:hip|omp|arc|ocl)(?:[-_/]|$)",
    re.IGNORECASE,
)


def _code(text: str) -> str:
    return _NON_CODE.sub(lambda m: m[0] if re.fullmatch(_FLAG, m[0]) else " ", text)


@dataclass
class _Records:
    groups: dict[str, str] = field(default_factory=dict)
    spellings: set[str] = field(default_factory=set)
    # Diagnostic ID -> group identifier or quoted inline flag.
    warnings: dict[str, str] = field(default_factory=dict)

    def read(self, text: str, groups_file: bool) -> None:
        code = _code(text)
        self.spellings.update(_SPELLING.findall(code))
        if groups_file:
            self.groups.update(_GROUP.findall(code))
        else:
            for diagnostic, group, literal in _WARNING.findall(code):
                self.warnings[diagnostic] = group or literal


def _records(files: list[PullFile]) -> tuple[_Records, _Records]:
    before, after = _Records(), _Records()
    for entry in files:
        path = entry.get("filename", "")
        if path != GROUPS_TD and not _FRONTEND.fullmatch(path):
            continue
        # Reconstruct each side with context, never joining unrelated hunks.
        for hunk in re.split(
            r"^@@[^\n]*\n", entry.get("patch") or "", flags=re.MULTILINE
        )[1:]:
            lines = hunk.splitlines()
            for side, sign in ((before, "-"), (after, "+")):
                text = "\n".join(
                    line[1:] for line in lines if line.startswith((sign, " "))
                )
                side.read(text, path == GROUPS_TD)
    return before, after


def _language(files: list[PullFile]) -> str | None:
    """Use the test languages as evidence when the diagnostic name is generic."""
    languages: set[str] = set()
    for entry in files:
        path = entry.get("filename", "")
        if not path.startswith("clang/test/") or entry.get("status") == "removed":
            continue
        test = PurePosixPath(path)
        if path.startswith(
            ("clang/test/Driver/", "clang/test/CodeGen")
        ) or _OTHER_LANGUAGE.search(path):
            languages.add("other")
        elif test.suffix == ".c":
            languages.add("c")
        elif test.suffix in {".cpp", ".cc", ".cxx", ".C", ".cppm"}:
            languages.add("cpp")
        elif test.suffix in {".m", ".mm", ".cl", ".cu", ".hip", ".hlsl", ".s", ".ll"}:
            languages.add("other")
    if not languages or "cpp" in languages:
        return "cpp"
    return "c" if "c" in languages else None


def new_clang_diagnostics(files: list[PullFile]) -> dict[str, str]:
    """Map each new -W spelling (without -W) to one CTIT trigger language."""
    before, after = _records(files)
    if not after.warnings:
        return {}
    language = _language(files)
    if not language:
        return {}

    flags: dict[str, str] = {}
    for diagnostic, group in after.warnings.items():
        if before.warnings.get(diagnostic) == group:
            continue
        literal = group if group.startswith('"') else after.groups.get(group)
        if not literal or literal in before.spellings:
            continue
        flag = literal.strip('"')
        # Driver and frontend action diagnostics (backend, output files, etc.)
        # don't describe C/C++ source that clang-tidy can check.
        if diagnostic.startswith(("warn_drv_", "warn_fe_")) or any(
            _OTHER_LANGUAGE.search(name) for name in (diagnostic, group, flag)
        ):
            continue
        flags[flag] = language
    return flags

#!/usr/bin/env python3
"""Add the AI analysis to issue.md and trim it to fit GitHub's comment size limit.

The AI analysis goes before every other collapsed block, since it is read most.
If the comment is too long, it drops in this order:
  1. The notes of each diagnostic.
  2. The diagnostics, keeping the summary tables and the AI analysis.
  3. The AI analysis, keeping the diagnostics if they fit on their own.
"""

import argparse
import os
import re
import sys

from testers.generate_report import AI_MARKER, DIAGNOSTICS_MARKER, RESULTS_MARKER

GITHUB_COMMENT_LIMIT = 65536
_AI_TITLE = "AI False-Positive Analysis"
_DETAILS_TAG = re.compile(r"</?details>")
_NOTES_PATTERN = re.compile(
    r"^Notes:\n(?:_[^\n]*_\n\n)?(?:\d+\. [^\n]*\n)+", re.MULTILINE
)


def _find_details_blocks(text: str) -> list[tuple[int, int]]:
    """Return (start, end) index pairs for every top-level <details> block."""
    spans: list[tuple[int, int]] = []
    depth = 0
    start = 0
    for tag in _DETAILS_TAG.finditer(text):
        if tag.group() == "<details>":
            if depth == 0:
                start = tag.start()
            depth += 1
        elif depth:
            depth -= 1
            if depth == 0:
                spans.append((start, tag.end()))
    return spans


def _remove_spans(text: str, spans: list[tuple[int, int]]) -> str:
    """Return *text* with the given (start, end) ranges removed."""
    if not spans:
        return text
    parts: list[str] = []
    prev = 0
    for start, end in spans:
        parts.append(text[prev:start])
        prev = end
    parts.append(text[prev:])
    return "".join(parts)


def insert_ai_analysis(content: str, report: str) -> str:
    """Return *content* with the AI analysis at its marker or before the diagnostics."""
    section = (
        f"<details>\n<summary><b>{_AI_TITLE}</b></summary>\n\n"
        f"{report.strip()}\n\n</details>\n\n"
    )
    marker = content.find(AI_MARKER)
    if marker == -1:
        marker = content.find(DIAGNOSTICS_MARKER)
    if marker == -1:
        return content.rstrip("\n") + "\n\n" + section
    return content[:marker] + section + content[marker:]


def _find_ai_blocks(text: str) -> list[tuple[int, int]]:
    return [
        (start, end)
        for start, end in _find_details_blocks(text)
        if _AI_TITLE in text[start:end]
    ]


def _split(results: str) -> tuple[str, str, str]:
    """Split the results into the summary, the AI analysis and the diagnostics."""
    ai_spans = _find_ai_blocks(results)
    ai = "\n\n".join(results[start:end] for start, end in ai_spans)
    rest = _remove_spans(results, ai_spans)
    start = rest.find(DIAGNOSTICS_MARKER)
    if start == -1:
        start = rest.find("<details>")
    if start == -1:
        return rest, ai, ""
    return rest[:start], ai, rest[start:]


def _strip_notes(text: str) -> str:
    """Return *text* without diagnostic notes, saying so if it had any."""
    stripped, count = _NOTES_PATTERN.subn("", text)
    if not count:
        return text
    return (
        stripped.rstrip()
        + "\n\n_Diagnostic notes are omitted to fit the comment size limit._"
    )


def slim_comment(content: str, artifact_url: str) -> str:
    """Return content slimmed to fit within GITHUB_COMMENT_LIMIT."""
    if len(content) <= GITHUB_COMMENT_LIMIT:
        return content

    artifact_link = (
        f"\n\n[Full per-project details in workflow artifacts]({artifact_url})\n"
    )

    marker = content.find(RESULTS_MARKER)
    kept, results = (
        ("", content) if marker == -1 else (content[:marker], content[marker:])
    )

    # The AI analysis is among the changes if there is a baseline.
    kept_without_ai = _remove_spans(kept, _find_ai_blocks(kept))
    summary, ai, diagnostics = _split(results)
    diagnostics = _strip_notes(diagnostics)
    slimmed = ""
    for opening, parts in (
        (kept, (summary, ai, diagnostics)),
        (kept, (summary, ai)),
        (kept_without_ai, (summary, diagnostics)),
        (kept_without_ai, (summary,)),
    ):
        body = "\n\n".join(part.strip("\n") for part in parts if part.strip())
        slimmed = opening + body + artifact_link
        if len(slimmed) <= GITHUB_COMMENT_LIMIT:
            break
    return slimmed


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", help="Path to issue.md (edited in place)")
    parser.add_argument("artifact_url", help="Workflow artifact URL to link to")
    parser.add_argument(
        "--ai-report", help="AI analysis (report.md) to add, if the file exists"
    )
    args = parser.parse_args()

    try:
        with open(args.file) as file:
            content = file.read()
    except OSError as e:
        print(f"Error reading {args.file}: {e}", file=sys.stderr)
        sys.exit(1)

    if args.ai_report and os.path.isfile(args.ai_report):
        with open(args.ai_report) as file:
            content = insert_ai_analysis(content, file.read())

    slimmed = slim_comment(content, args.artifact_url)

    if len(slimmed) > GITHUB_COMMENT_LIMIT:
        print(
            f"Warning: slimmed comment is {len(slimmed)} chars "
            f"(limit is {GITHUB_COMMENT_LIMIT})",
            file=sys.stderr,
        )

    try:
        with open(args.file, "w") as f:
            f.write(slimmed)
    except OSError as e:
        print(f"Error writing {args.file}: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()

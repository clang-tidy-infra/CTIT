#!/usr/bin/env python3
"""Trim issue.md to fit GitHub's comment size limit.

Algorithm:
  1. If content fits within limit -> return as-is.
  2. If too long -> strip the notes of each diagnostic.
  3. If still too long -> also strip AI analysis.
  4. If still too long -> strip the diagnostics, keeping the summary tables.
"""

import argparse
import re
import sys

from testers.generate_report import DIAGNOSTICS_MARKER, RESULTS_MARKER

GITHUB_COMMENT_LIMIT = 65536
_AI_MARKER = "AI False-Positive Analysis"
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

    results = _strip_notes(results)
    slimmed = kept + results.rstrip() + artifact_link
    if len(slimmed) <= GITHUB_COMMENT_LIMIT:
        return slimmed

    spans = _find_details_blocks(results)
    ai_spans = [(s, e) for s, e in spans if _AI_MARKER in results[s:e]]
    slimmed = kept + _remove_spans(results, ai_spans).rstrip() + artifact_link
    if len(slimmed) <= GITHUB_COMMENT_LIMIT:
        return slimmed

    # If still too long, keep only what comes before the diagnostics.
    end = results.find(DIAGNOSTICS_MARKER)
    if end == -1:
        end = results.find("<details>")
    summary = results[:end] if end != -1 else results
    return kept + summary.rstrip() + artifact_link


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", help="Path to issue.md (edited in place)")
    parser.add_argument("artifact_url", help="Workflow artifact URL to link to")
    args = parser.parse_args()

    try:
        with open(args.file) as file:
            content = file.read()
    except OSError as e:
        print(f"Error reading {args.file}: {e}", file=sys.stderr)
        sys.exit(1)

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

import argparse
import json
import sys
from dataclasses import dataclass
from typing import Any

from testers.toolchain import NAME_RE
from testers.analyze import (
    ANALYZER_PREFIX,
    needs_static_analyzer,
    names_compiler_warnings,
)


@dataclass
class ParseResult:
    pr_link: str
    check_name: str
    tidy_config: str
    compare_baseline: bool = False
    profile: str = ""
    static_analyzer: bool = False


def _analyzer_option(check_name: str, key: str, value: str) -> tuple[str, str]:
    """Return the CheckOptions key and value of a static analyzer option.

    clang-tidy hands ``clang-analyzer-<checker>:<option>`` to the analyzer and
    silently drops ``<checker>.<option>``. An option can belong to another
    checker, such as the modeling checker behind the tested one, so a line may
    name it: ``unix.DynamicMemoryModeling:Optimistic: true``.
    """
    # Checker names always contain a dot, option names never do.
    if "." not in key:
        return f"{check_name}:{key}", value
    option, _, value = value.partition(":")
    checker: str = key.removeprefix(ANALYZER_PREFIX)
    return f"{ANALYZER_PREFIX}{checker}:{option.strip()}", value.strip()


def _looks_like_pr_link(token: str) -> bool:
    return "://" in token or token.startswith("github.com/")


def _parse_profile(lines: list[str]) -> str:
    """Read the optional '/profile NAME' line."""
    commands = [line.split() for line in lines if line.split()[0] == "/profile"]
    if not commands:
        return ""
    if len(commands) > 1:
        raise ValueError("Only one /profile line is allowed")
    args = commands[0][1:]
    if len(args) != 1 or not NAME_RE.fullmatch(args[0]):
        raise ValueError("Use '/profile NAME', for example '/profile libcxx-21'")
    return args[0]


def parse_body(body: str) -> ParseResult:
    """Parse an issue body into the PR link, check name, and clang-tidy config."""
    body = body.strip()
    if not body:
        raise ValueError("Empty body")

    lines: list[str] = [line.strip() for line in body.splitlines() if line.strip()]
    if not lines:
        raise ValueError("No valid lines found")

    # Parse first line: [PR_URL] CHECK_NAME
    first_line: str = lines[0]
    parts: list[str] = first_line.split()
    pr_link: str = ""
    if _looks_like_pr_link(parts[0]):
        pr_link = parts[0]
        parts = parts[1:]
    if not parts:
        raise ValueError("First line must contain CHECK_NAME, optionally after PR_URL")

    check_name: str = parts[0]

    # Parse options [OPTION_NAME]: [VALUE]
    check_options: dict[str, str] = {}
    for line in lines[1:]:
        if ":" not in line or line.split()[0] == "/profile":
            continue

        key_raw, value_raw = line.split(":", 1)
        key: str = key_raw.strip()
        value: str = value_raw.strip()

        if check_name.startswith(ANALYZER_PREFIX):
            full_key, value = _analyzer_option(check_name, key, value)
        elif "." in key:
            prefix, actual_key = key.split(".", 1)
            if prefix != check_name:
                print(
                    f"Warning: Prefix mismatch. Expected '{check_name}', got '{prefix}'. "
                    f"Overriding to '{check_name}.{actual_key}'",
                    file=sys.stderr,
                )
            full_key = f"{check_name}.{actual_key}"
        else:
            full_key = f"{check_name}.{key}"

        check_options[full_key] = value

    tidy_config: str = ""
    if check_options:
        config_dict: dict[str, Any] = {"CheckOptions": check_options}
        tidy_config = json.dumps(config_dict)

    return ParseResult(
        pr_link=pr_link,
        check_name=check_name,
        tidy_config=tidy_config,
        # A Clang PR changes warnings that already fire, so show what changed.
        compare_baseline=bool(pr_link)
        and ("/baseline" in lines[1:] or names_compiler_warnings(check_name)),
        profile=_parse_profile(lines[1:]),
        static_analyzer=needs_static_analyzer(check_name),
    )


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Parse issue body for PR link, check name, and tidy configuration."
    )
    parser.add_argument("output_env_file", help="Path to the output environment file.")
    args = parser.parse_args()

    try:
        body: str = sys.stdin.read()
        result = parse_body(body)

        with open(args.output_env_file, "a") as f:
            f.write(f"PR_LINK<<EOF\n{result.pr_link}\nEOF\n")
            f.write(f"CHECK_NAME<<EOF\n{result.check_name}\nEOF\n")
            f.write(f"TIDY_CONFIG<<EOF\n{result.tidy_config}\nEOF\n")
            f.write(f"COMPARE_BASELINE={str(result.compare_baseline).lower()}\n")
            f.write(f"PROFILE={result.profile}\n")
            f.write(
                f"CTIT_STATIC_ANALYZER={'ON' if result.static_analyzer else 'OFF'}\n"
            )
    except OSError as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()

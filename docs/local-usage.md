# Run CTIT locally

The `ctit` command-line tool runs the same steps as the GitHub service on your
own machine. To test a check through the service instead, see the
[README](../README.md#test-a-check-from-an-llvm-pull-request).

## Requirements

- Linux
- Python 3.10 or newer
- Git, CMake, and Ninja
- Clang as the C and C++ compiler
- A `clang-tidy` binary and the `run-clang-tidy` script. You can use a
  packaged clang-tidy, or [build a patched one](#test-a-patched-clang-tidy).

Alternatively, build the CI runner image, which has all of these installed:

```bash
make build-container    # builds the ctit-runner image
```

## Install

```bash
git clone https://github.com/clang-tidy-infra/CTIT.git
cd CTIT
pip install -e .
```

## Basic workflow

Run these commands from the repository root. Each step writes its output to the
current directory.

```bash
# 1. Clone every test project at its pinned commit into test_projects/
ctit clone

# 2. Run CMake for each project and build any generated sources it needs
CC=clang CXX=clang++ ctit configure

# 3. Run one check on every project; logs go to logs/<project>.log
ctit analyze --check-name bugprone-argument-comment

# 4. Turn the logs into a Markdown report (issue.md)
ctit report
```

`clone` and `configure` only need to run once. After that, you can run
`analyze` and `report` repeatedly for different checks.

Pass check options as a clang-tidy configuration string:

```bash
ctit analyze --check-name readability-identifier-naming \
  --tidy-config '{"CheckOptions": {"readability-identifier-naming.VariableCase": "camelBack"}}'
```

## Test a patched clang-tidy

The `llvm-project` submodule is the LLVM revision CTIT tests against. To test a
pull request locally, apply its diff to the submodule and build clang-tidy with
`build.sh`:

```bash
git submodule update --init llvm-project
curl -L https://github.com/llvm/llvm-project/pull/123456.diff \
  | git -C llvm-project apply --exclude='*/test/*' --exclude='*.rst' --exclude='*.md'
bash build.sh    # builds llvm-project/build/bin/clang-tidy

ctit analyze --check-name bugprone-argument-comment \
  --clang-tidy-binary llvm-project/build/bin/clang-tidy \
  --run-tidy-script llvm-project/clang-tools-extra/clang-tidy/tool/run-clang-tidy.py
ctit report
```

`build.sh` reads these optional environment variables: `CTIT_JOBS` (Ninja job
count), `LLVM_USE_LINKER` (for example `lld` or `mold`),
`LLVM_TARGETS_TO_BUILD` (default `Native`), and `CTIT_STATIC_ANALYZER` (`ON` to
build the static analyzer, see below). It uses `sccache` automatically
when it is installed.

To compare against unpatched LLVM, analyze with an unpatched clang-tidy first,
then pass both log directories to `report` and, for the AI analysis,
`report-template`:

```bash
ctit analyze --check-name my-check --clang-tidy-binary /path/to/unpatched/clang-tidy \
  --log-dir logs/baseline
ctit analyze --check-name my-check --clang-tidy-binary llvm-project/build/bin/clang-tidy
ctit report --baseline-log-dir logs/baseline
ctit report-template --baseline-log-dir logs/baseline
```

Pass `--enable-check-profile` to both `analyze` runs to also compare how long
each check took.

## Check fix-its

`--check-fixits` applies the fix-its and reports the ones that break
compilation:

```bash
ctit analyze --check-name modernize-use-nullptr --check-fixits
ctit report
```

Each source file is compiled with only its own fix-its, like after
`clang-tidy -fix file.cpp`. The sources in `test_projects/` stay unchanged.
`clang-apply-replacements` must be next to clang-tidy or in `PATH`. All results
are in `logs/<project>.fixits.json`; a report against a baseline leaves them out.

## Static analyzer checks

`clang-analyzer-*` checks need a clang-tidy built with the static analyzer.
Packaged clang-tidy binaries usually have it. `build.sh` leaves it out unless
`CTIT_STATIC_ANALYZER=ON` is set:

```bash
CTIT_STATIC_ANALYZER=ON bash build.sh

ctit analyze --check-name 'clang-analyzer-*' \
  --clang-tidy-binary llvm-project/build/bin/clang-tidy \
  --run-tidy-script llvm-project/clang-tools-extra/clang-tidy/tool/run-clang-tidy.py
ctit report
```

`clang-analyzer-*` includes the alpha checkers, since `ctit analyze` always
enables them. An analyzer option key joins the checker and the option with a
colon. The option may belong to another checker than the one you run:

```bash
ctit analyze --check-name clang-analyzer-unix.Malloc \
  --tidy-config '{"CheckOptions": {"clang-analyzer-unix.DynamicMemoryModeling:Optimistic": "true"}}'
```

A key such as `clang-analyzer-unix.Malloc.Optimistic`, with a dot, is silently
ignored.

## Clang compiler warnings

`clang-diagnostic-<flag>` reports the Clang warning `-W<flag>`. `ctit analyze`
passes `-W<flag>` and `-Wno-error=<flag>` after each project's own flags, so the
warning fires even where a project disables it:

```bash
ctit analyze --check-name clang-diagnostic-unused-but-set-variable \
  --clang-tidy-binary llvm-project/build/bin/clang-tidy \
  --run-tidy-script llvm-project/clang-tools-extra/clang-tidy/tool/run-clang-tidy.py
```

A glob such as `clang-diagnostic-unused-*` turns on only the group its prefix
names, here `-Wunused`. Warnings outside that group, such as
`-Wunused-parameter`, are reported only where the project enables them.

A LifetimeSafety name turns on `-Wlifetime-safety-all`, plus
`-Wlifetime-safety-experimental` if the name can match an experimental warning,
which `-Wlifetime-safety-all` leaves out. So `clang-diagnostic-lifetime-safety-*`
turns on both groups, and `clang-diagnostic-lifetime-safety-experimental-*`
only the experimental one. `--check-name` still selects the reported warnings.

## Command reference

Run `ctit <command> --help` for the full list of options.

| Command                | What it does                                                                                                                     | Useful options                                                                                                                                                                     |
|------------------------|----------------------------------------------------------------------------------------------------------------------------------|------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| `ctit clone`           | Clones the test projects at their pinned commits.                                                                                | `--work-dir` (default `test_projects`), `--config` (default: the bundled `projects.json`)                                                                                          |
| `ctit configure`       | Runs CMake for each project, builds required targets, and removes project `.clang-tidy` files so they cannot override the check. | `--work-dir`, `--config`                                                                                                                                                           |
| `ctit analyze`         | Runs the check on every project with `run-clang-tidy`.                                                                           | `--check-name` (required), `--clang-tidy-binary`, `--run-tidy-script`, `--tidy-config`, `--log-dir` (default `logs`), `--skip-headers`, `--enable-check-profile`, `--check-fixits` |
| `ctit report`          | Writes a Markdown report of all diagnostics.                                                                                     | `--log-dir`, `--output` (default `issue.md`), `--baseline-log-dir`, `--baseline-revision`                                                                                          |
| `ctit report-template` | Writes `report.md`, the table the AI agent fills in with true or false positive verdicts. See [AGENTS.md](../AGENTS.md).         | `--log-dir`, `--output`, `--baseline-log-dir` (only the diagnostics that changed get rows)                                                                                         |

Set `CTIT_JOBS` to limit how many clang-tidy processes `analyze` runs in
parallel.

## Shell completion

```bash
# Bash
echo 'eval "$(register-python-argcomplete ctit)"' >> ~/.bashrc

# Zsh
echo 'eval "$(register-python-argcomplete ctit)"' >> ~/.zshrc

# Fish
register-python-argcomplete --shell fish ctit > ~/.config/fish/completions/ctit.fish
```

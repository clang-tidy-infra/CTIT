# CTIT: Clang-Tidy Integration Tester

CTIT runs a clang-tidy check against a corpus of real open-source C and C++
projects and reports every diagnostic it produces. Use it to find false
positives, crashes, and slowdowns in a check before it lands in LLVM.

To use the GitHub service, open an issue in this repository with an
`llvm/llvm-project` pull request URL and a check name. CTIT applies the patch,
builds clang-tidy, runs the check on every test project, and posts the results
as a comment on the issue. You can also install the `ctit` Python package and
run the same clone, build, analyze, and report steps on your own machine.

- [Test a check from an LLVM pull request](#test-a-check-from-an-llvm-pull-request)
- [Run CTIT locally](docs/local-usage.md)
- [Toolchain profiles](docs/toolchain-profiles.md)
- [Test projects](docs/test-projects.md)
- [Contributing to CTIT](CONTRIBUTING.md)

## Test a check from an LLVM pull request

### Who can start a run

Runs start only for users with commit access to `llvm/llvm-project`. If you do
not have commit access, open the issue anyway and ask a clang-tidy maintainer
or reviewer to comment `/redo` on it. Their comment starts the run.

### Steps

1. [Open a new issue](https://github.com/clang-tidy-infra/CTIT/issues/new/choose) using the **Integration test**
   template.
2. Replace the issue body with your request (see the format below).
3. Make sure the issue has the `test-cpp` or `test-c` label, since the label
   starts the run. The template adds `test-cpp` for you.
4. Wait for the results. CTIT posts a "Run started" comment with a link to the
   workflow run, and replaces it with the report when the run finishes.

### Issue body format

```text
[PR_URL] CHECK_NAME
[OPTION_NAME: VALUE]
[OPTION_NAME: VALUE]
[/baseline]
[/profile PROFILE_NAME]
```

| Part                 | Required | Description                                                                                                                                         |
|----------------------|----------|-----------------------------------------------------------------------------------------------------------------------------------------------------|
| `PR_URL`             | No       | URL of the `llvm/llvm-project` pull request to test. Omit it to test a check that already exists on LLVM `main`.                                    |
| `CHECK_NAME`         | Yes      | The clang-tidy check to run, for example `bugprone-argument-comment`. Glob patterns such as `bugprone-*` also work.                                 |
| `OPTION_NAME: VALUE` | No       | Check options, one per line. CTIT adds the `CHECK_NAME.` prefix for you, so write `VariableCase`, not `readability-identifier-naming.VariableCase`. |
| `/baseline`          | No       | Also run the check on unpatched LLVM `main`, list the diagnostics the PR adds or removes, and compare check times. Only works with a `PR_URL`.      |
| `/profile`           | No       | Build the test projects using Clang 21 with `libstdcxx-15` (the default), `libstdcxx-13`, or `libcxx-21`; or Clang 22 with `libcxx-24` (snapshot). |

### Examples

Test a check from a pull request:

```text
https://github.com/llvm/llvm-project/pull/123456 bugprone-argument-comment
```

Test a pull request with check options:

```text
https://github.com/llvm/llvm-project/pull/123456 readability-identifier-naming
VariableCase: camelBack
VariablePrefix: v_
```

Compare a pull request against the current behavior of the check on `main`:

```text
https://github.com/llvm/llvm-project/pull/123456 readability-identifier-naming
/baseline
```

Test a pull request against libc++ instead of the default libstdc++:

```text
https://github.com/llvm/llvm-project/pull/123456 bugprone-use-after-move
/profile libcxx-21
```

Test a check that already exists upstream, with no patch:

```text
readability-identifier-naming
VariableCase: camelBack
```

### What a run does

1. Downloads the pull request diff and applies it to the pinned LLVM checkout.
   Test files and documentation (`*/test/*`, `*.rst`, `*.md`) are excluded
   from the patch.
2. Builds `clang-tidy` with assertions enabled.
3. Configures every [test project](docs/test-projects.md) with CMake and runs the
   check on it with `run-clang-tidy`.
4. If the pull request adds the check, applies its fix-its to copies of the
   sources and checks that they still compile.
5. Posts a report listing every diagnostic per project, with links to the
   exact source lines, and the fix-its that break compilation.
6. Asks an AI agent to label each diagnostic as a true positive, a false
   positive, or uncertain, and attaches its analysis to the report in a
   collapsed section. With `/baseline`, it labels only the diagnostics the PR
   adds or removes. The labels can be wrong, so check the diagnostics
   yourself before relying on them.

Full logs, `issue.md`, and `report.md` are uploaded as the `ctit-logs` workflow
artifact.

### Automatic runs

Every six hours (01:00, 07:00, 13:00 and 19:00 UTC), CTIT looks for
`llvm/llvm-project` pull requests updated in the last 24 hours. CTIT skips
drafts and pauses automatic runs while GitHub
reports merge conflicts. The nightly summary lists these conflicts. You can
still request a run with `/redo` on an existing issue.

- If a pull request adds a clang-tidy check or an analyzer checker, CTIT opens a
  `[Test] CHECK_NAME` issue.
- If it adds a C or C++ warning flag or a new warning to an existing flag, CTIT
  opens a `[Test] clang-diagnostic-<flag>` issue that compares against
  unpatched LLVM.
- If it only fixes existing clang-tidy checks, CTIT opens a
  `[Bugfix] CHECK_NAME` issue with `/baseline` for each of them. The pull
  request must target `main` and pass `Build and Test Linux`. If it also changes
  shared code such as `utils/`, open an issue by hand.

Checks run with their default options. If the pull request gets new commits,
CTIT runs the check again, at most once a day. The issue is closed when the pull
request is merged or closed.

To see which issues would be opened, run the **Nightly New Checks Analysis**
workflow from the Actions tab with `dry_run` checked.

### Rerun or stop a run

- To run again, for example after pushing new commits to the pull request,
  comment `/redo` on the issue. The new run hides the comments of earlier runs
  and the `/redo` comments that started them as outdated.
- To stop [automatic runs](#automatic-runs) for a pull request, remove the
  `test-cpp` and `test-c` labels from its issue.

### Manual runs from the Actions tab

Maintainers can start the **Integration Testing** workflow directly from
**Actions** > **Integration Testing** > **Run workflow**. Manual runs do not
post to an issue; the results are only in the workflow artifact. They accept
these inputs:

| Input              | Description                                              |
|--------------------|----------------------------------------------------------|
| `pr_link`          | Pull request URL. Leave empty to test unpatched LLVM.    |
| `check_name`       | The check to run.                                        |
| `extra_config`     | One check option, for example `VariableCase: camelBack`. |
| `compare_baseline` | Also run unpatched LLVM, like `/baseline`.               |
| `profile`          | Toolchain profile name, like `/profile`.                 |
| `skip_ai_analysis` | Skip the AI false-positive analysis step.                |

## Acknowledgements

1. CTIT is inspired by [Yingwei Zheng (dtcxzyw)'s
   llvm-fuzz-service](https://github.com/dtcxzyw/llvm-fuzz-service), which
   automates fuzzing of LLVM.
2. Thanks to [Yanzuo Liu (zwuis)](https://github.com/zwuis) for suggesting
   test ideas.
3. Thanks to [Victor Baranov (vbvictor)](https://github.com/vbvictor) for
   providing the x86 runner.
4. Thanks to [SOLE Lab](https://solelab.tech/) for providing the ARM runner.

# Toolchain profiles

A toolchain profile selects the Clang compiler and C++ standard library that
CTIT builds the test projects with. The clang-tidy binary under test stays the
same, but it sees the headers of the selected library, so a check can be tested
against libc++ as well as libstdc++.

## In an issue

Add `/profile NAME` to the issue body, as described in
[Issue body format](../README.md#issue-body-format). The runner image ships
these profiles:

| Profile        | Compiler | Standard library    |
|----------------|----------|---------------------|
| `libstdcxx-15` | Clang 21 | libstdc++ 15        |
| `libstdcxx-13` | Clang 21 | libstdc++ 13        |
| `libcxx-21`    | Clang 21 | libc++ 21           |
| `libcxx-24`    | Clang 22 | libc++ 24, snapshot |

Without `/profile`, the projects build with the image's default compilers,
Clang 21 and libstdc++ 15. An unknown name fails the run and lists the
available profiles.

The profiles live in
[`.github/workflows/containers/ctit-runner/toolchains/`](../.github/workflows/containers/ctit-runner/toolchains/).
The image copies them to `$CTIT_TOOLCHAIN_DIR` (`/opt/ctit/toolchains`) and
replaces `@TRIPLE@` with the target triple from `gcc -dumpmachine`.

## Locally

Pass the same profile file to `configure` and `analyze`:

```bash
ctit configure --toolchain libcxx-21.json
ctit analyze --check-name bugprone-use-after-move --toolchain libcxx-21.json
```

Each profile builds into `build-ctit/<key>/` inside every project instead of
`build/`, and `analyze` writes its logs to `logs/<key>/` unless `--log-dir` is
given. The key is the profile name plus a hash of all its fields, so changing a
profile starts new builds. `analyze` stops if a project was not configured
with that profile.

## Profile format

A profile is a JSON object:

```json
{
  "name": "libcxx-21",
  "stdlib": "libc++",
  "cc": "/usr/bin/clang-21",
  "cxx": "/usr/bin/clang++-21",
  "include_dir": "/usr/lib/llvm-21/include/c++/v1",
  "library_dir": "/usr/lib/llvm-21/lib"
}
```

| Field             | Description                                                                                       |
|-------------------|---------------------------------------------------------------------------------------------------|
| `name`            | Letters, digits, `.`, `_`, and `-`.                                                               |
| `stdlib`          | `libstdc++` or `libc++`.                                                                          |
| `cc`, `cxx`       | The `clang` and `clang++` to build with. Other compilers are rejected.                            |
| `library_dir`     | Directory of the standard library binaries. Projects link and run against it through an rpath.   |
| `gcc_install_dir` | `libstdc++` only. The GCC installation whose libstdc++ to use, passed as `--gcc-install-dir`.     |
| `include_dir`     | `libc++` only. The libc++ headers, used instead of the compiler's own.                            |

Every path must be absolute, exist, and contain no whitespace. Unknown or
missing fields are errors.

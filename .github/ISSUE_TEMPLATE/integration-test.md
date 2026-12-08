---
name: Integration test
about: Test a clang-tidy check from an LLVM pull request.
title: "[Test] "
labels: test-cpp
assignees: ''

---

https://github.com/llvm/llvm-project/pull/REPLACE_ME CHECK_NAME

<!-- Runs start only for users with commit access to `llvm/llvm-project`. Without it, ask a clang-tidy maintainer or reviewer to run analysis -->
<!-- Replace the first line with your LLVM PR URL and clang-tidy check name. -->
<!-- To pass check options, add them below, one per line, e.g `OPTION_NAME: VALUE`. -->
<!-- To build the projects with another C++ standard library, add e.g. `/profile libcxx-21`. -->
<!-- Available profiles: libstdcxx-13, libstdcxx-15, libcxx-21 (Clang 21), and libcxx-24 (Clang 22, libc++ snapshot). Omitting /profile uses Clang 21 with libstdc++ 15. -->
<!-- To test a Clang compiler warning, use `clang-diagnostic-<flag>` as the check name, e.g. `clang-diagnostic-shadow`. -->

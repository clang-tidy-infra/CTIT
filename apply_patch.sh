#!/bin/bash
set -euo pipefail

patch_failed() {
    echo "PATCH_FAILURE=$1" >> "$GITHUB_ENV"
    exit 1
}

apply_patch() {
    # Keep Git's diagnostics out of logs/*.log, which are parsed as project runs.
    LC_ALL=C git -C llvm-project apply "$@" \
        --exclude='*/test/*' --exclude='*.rst' --exclude='*.md' ../patch.diff \
        2>&1 | tee patch-apply.log >&2 || patch_failed "$mode"
}

mode=$1
case "$mode" in
    check)
        wget -O patch.diff -- "${PR_LINK%/}.diff" || patch_failed download
        apply_patch --check
        ;;
    apply)
        apply_patch
        PATCH_SHA256=$(sha256sum patch.diff | cut -d ' ' -f 1)
        echo "COMMIT_URL=$PR_LINK" >> "$GITHUB_ENV"
        echo "PATCH_SHA256=$PATCH_SHA256" >> "$GITHUB_ENV"
        ;;
    *)
        echo "Usage: $0 check|apply" >&2
        exit 2
        ;;
esac

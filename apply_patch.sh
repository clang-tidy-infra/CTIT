#!/bin/bash
set -euo pipefail

apply_patch() {
    git -C llvm-project apply "$@" \
        --exclude='*/test/*' --exclude='*.rst' --exclude='*.md' ../patch.diff
}

case "$1" in
    check)
        wget -O patch.diff -- "${PR_LINK%/}.diff"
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

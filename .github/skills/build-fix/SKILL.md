---
name: build-fix
description: "Diagnose and fix a build, test, or CI failure"
disable-model-invocation: true
---
# Build and Test Failure Resolution

1. Capture the full relevant error and identify the command that produced it.
2. Trace the root cause in the affected code or configuration.
3. Make the smallest in-scope correction; do not suppress diagnostics or skip checks as a workaround.
4. Rerun the failing command, then the narrowest related verification.
5. Summarize the cause, change, and results.

Preserve unrelated worktree changes. If a fix requires files outside the approved scope, stop and request approval.

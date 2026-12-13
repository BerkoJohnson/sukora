---
name: tdd
description: Apply a focused test-first workflow to a change
disable-model-invocation: true
---
# Test-First Workflow

For behavior changes, add a focused test that captures the requested behavior and would fail before the fix when practical.

1. **RED** — run the relevant test and confirm it fails for the expected reason.
2. **GREEN** — make the smallest change that satisfies the requirement.
3. **VERIFY** — rerun the focused test and the narrowest relevant checks.

Follow the repository's existing test patterns. Add only tests for behavior introduced or fixed; do not impose blanket coverage targets or unnecessary test layers. Preserve unrelated worktree changes.

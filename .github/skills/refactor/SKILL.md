---
name: refactor
description: Simplify code without changing externally observable behavior
disable-model-invocation: true
---
# Refactor

Refactor only the approved scope and preserve observable behavior.

1. Confirm the relevant behavior and tests.
2. Identify a specific duplication, complexity, or clarity problem.
3. Make one focused structural improvement without adding speculative abstractions.
4. Rerun the narrowest relevant tests and checks.

Do not mix refactoring with unrelated features or bug fixes. Preserve unrelated worktree changes, and ask before expanding the approved file scope.

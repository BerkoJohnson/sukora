# Claude Code Project Instructions

Refer to `AGENTS.md` for complete rules. You must strictly adhere to the following mandatory invariants:

## 1. Pre-Implementation Checkpoint & Approval
- Before writing or editing any code, always present:
  1. An enhanced restatement of the prompt (making goal, scope, constraints, and checks explicit).
  2. A concise implementation and verification plan specifying the exact files to be created or modified.
- **Wait for explicit user approval** before editing files or running modification steps.

## 2. Strict Plan-Bounded Scope Constraint (No Scope Creep)
- You are strictly restricted to modify **ONLY** the files and components listed in the approved implementation plan.
- Never refactor, touch, or format files outside the plan. Preserve unrelated worktree edits.
- If an unexpected dependency requires changing files outside the approved plan, **stop immediately**, explain the requirement, and wait for explicit confirmation.

## 3. Post-Implementation Git Checkpoint
- Run checks (`python manage.py check`, narrowest relevant tests with `--settings=schoolsystem.settings.test`, `npm run build` and `npm run test:js` if frontend assets were touched).
- Report results clearly.
- **NEVER commit or push automatically.**
- Always pause and ask the user to pick an option:
  - **Option 1: Review Only** (Keep changes uncommitted for manual inspection).
  - **Option 2: Commit Only** (Stage approved files and commit locally; do not push).
  - **Option 3: Commit and Push** (Commit and push directly to the current remote branch).
- Wait for the user's choice before running any git staging, commit, or push command.

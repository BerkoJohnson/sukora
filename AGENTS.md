# Project instructions

## 1. Pre-Implementation Checkpoint & Approval
- For every implementation request, first restate it as a concise, improved prompt
  that makes the goal, scope, constraints, and acceptance checks explicit. Preserve
  the user's intent; do not silently add requirements.
- Inspect only the relevant project context and code needed to form a reliable plan.
  Ask focused questions before planning only when a material ambiguity blocks a
  safe or useful implementation. Otherwise state reasonable assumptions.
- Present the improved prompt and a concise, ordered implementation and verification
  plan detailing the exact files to be created or modified.
- **Wait for explicit approval** from the user before editing code or performing
  implementation steps. Do not treat the original task prompt as approval to skip
  this checkpoint.

## 2. Strict Plan-Bounded Scope Constraint (No Scope Creep)
- Once the plan is approved, **modify ONLY the specific files and components listed
  in the approved implementation plan**.
- Never touch, reformat, or refactor unrelated files outside the agreed scope.
- Treat the worktree as shared. Preserve unrelated user edits and never revert them
  to get a clean tree.
- **Hard Stop on Scope Expansion:** If an unexpected dependency or new finding requires
  modifying any file or component outside the approved plan, **stop immediately**,
  explain the requirement, and wait for user approval before making those changes.

## 3. Post-Implementation Verification & Git Action Checkpoint
- After implementing the approved changes, run the narrowest relevant tests,
  `python manage.py check`, and frontend checks (`npm run build` / `npm run test:js`
  when assets or templates were touched).
- Report the changes and verification results clearly.
- **NEVER commit or push automatically without explicit instruction.**
- Always pause and present the user with these three explicit choices:
  - **Option 1: Review Only** (Leave all changes uncommitted in the working tree
    for manual review in the browser or via `git diff`).
  - **Option 2: Commit Only** (Stage only the approved files and create a clean
    local git commit with a conventional commit message; do NOT push).
  - **Option 3: Commit and Push** (Commit and push the changes directly to the
    active remote branch).
- Wait for the user to pick an option (e.g. typing "1", "2", or "3") before
  executing any git stage, commit, or push command.

## 4. Context & Workflow Invariants
- Before work, read `PROJECT_CONTEXT.md` and check `git status --short`.
- Use the context file to avoid rereading unchanged code. Recheck only when relevant
  files have changed, recorded details may be stale, or the task needs new evidence.
- For multi-step work, update `PROJECT_CONTEXT.md` with durable findings, verified
  file responsibilities, workflow invariants, and test commands. Keep task-specific
  plans separate; do not duplicate `README.md` or active `task_plan.md` content.
- Run the narrowest relevant tests. Check `task_plan.md` for test database isolation
  and environment cautions before running database tests (`--settings=schoolsystem.settings.test`).
- Preserve existing project patterns and validate the specific requested behavior
  after changes.

See `README.md` for repository setup and architecture, and `PROJECT_CONTEXT.md` for
current project orientation and verified workflow notes.

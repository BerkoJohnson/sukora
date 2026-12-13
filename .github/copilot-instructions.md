# GitHub Copilot Instructions

Refer to `AGENTS.md` for full project guidelines. Invariants for all code modifications:

1. **Plan & Confirmation**:
   - Provide an implementation plan with the exact files to be created/modified and wait for user approval before making changes.

2. **Scope Restriction**:
   - Modify ONLY the specific files listed in the approved plan. Do not touch or modify other files without explicit prior confirmation.

3. **Git Workflow Checkpoint**:
   - Run verification checks (`python manage.py check`, `npm run test:js`, relevant Django tests).
   - Never commit or push changes automatically.
   - Present the user with:
     - Option 1: Review Only
     - Option 2: Commit Only
     - Option 3: Commit and Push
   - Wait for the user's choice before running any git commands.

## What and why
<!-- What changes and why. Name the task it completes, e.g. M06-14 (see documentation_Notesmate/BUILD_ORDER.md). -->

## How it was checked
- [ ] `python scripts/dev.py test` in the changed repo (the composed suite); also with `TEST_DATABASE_URL` (PostgreSQL) if models or queries changed
- [ ] `python scripts/dev.py frontend` if screens changed
- [ ] A migration in my module's own `app/migrations/<mXX>/versions/` if a model changed
- [ ] Task ticked in the plan (plan_in_depth_Notesmate); decision-log entry if a future developer would ask "why?"
- [ ] No secrets, keys or `keys.txt` in the diff

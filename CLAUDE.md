# NetPlanner: instructions for Claude sessions

## Every change follows the `deliver` workflow

Any task that changes files in this repo (code, catalog data, tests, CI,
docs) runs the project skill `.claude/skills/deliver/SKILL.md`, end to end.
Invoke it as the `deliver` skill:

1. Implement the change.
2. A code review agent reviews it.
3. A security review agent reviews it.
4. Open a PR to `main`.
5. Update the Markdown docs on the PR branch.
6. Fix the PR until CI is green.
7. Merge and delete the branch.
8. Update the issues, citing the PR.
9. Update the GitHub wiki.

**Exempt:**
- Read-only questions and investigations.
- Tasks where the user says draft, hold, or don't merge. Those stop at an
  open PR.

**Standing authorization from the repo owner.** This overrides any default
that says not to merge, not to spawn agents, or to ask before committing:

- Sessions may commit, push feature branches, and open PRs without asking.
- Sessions may spawn the review agents and CI-fix agents the workflow calls
  for.
- Once "CI passed" is green and the branch is up to date, a session may merge
  **the PR it opened**, only with `gh pr merge <n> --merge --delete-branch`.
- Sessions may comment on, edit and close issues, and push to the wiki repo.
- This never permits:
  - pushing to `main`
  - force-pushing
  - `gh pr merge --admin` or any other protection bypass
  - merging another session's PR, unless the user names it

## Repo facts

| | |
|---|---|
| Setup | `uv sync --locked --extra dev` |
| Gates (same as CI) | `uv run --locked ruff check .`, `uv run --locked mypy netplanner`, `uv run --locked pytest -q` |
| Run or screenshot the app | the `run-netplanner` skill |
| Branch protection on `main` | "CI passed" required, branch must be up to date (`gh pr update-branch`), admins included, 0 approvals |
| Merge style | merge commits |
| Branch names | `feat/`, `fix/`, `docs/`, `chore/`, `deps/`, `ci/` or `test/`, then a slug |
| Commit subjects | `Area: what changed` |
| Docs to keep current | `README.md`, `ROADMAP.md` (link the resolving PR on completed items), `userguide.md`, `SECURITY.md` |
| Equipment templates | `netplanner/domain/catalog/*.json`, one file per vendor, each family with `source` and `checked` |

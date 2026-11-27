---
name: deliver
description: The required end-to-end workflow for every task that changes files in the NetPlanner repo. Takes the task through implementation, a code review agent, a security review agent, a pull request to main, CI fixes until green, merge with branch deletion, issue updates citing the PR, Markdown doc updates, and the GitHub wiki. Use for any code, data, test, CI or doc change, whether or not the user names the workflow. Skip it for read-only questions, or when the user says draft, hold, or don't merge.
---

# deliver: task to merged PR to updated issues, docs and wiki

The repo owner made this the standing workflow for every change (see
`CLAUDE.md`). Run the steps in order and don't skip one. If a step can't
complete, stop and report it with `needs input:` or `failed:`. The one
exception is the wiki step, which is skipped and reported, never treated as
blocking.

Throughout this file, `<n>` is the PR number and `<sha>` is its merge commit.

## 0. Isolate

- Work in a worktree on a fresh branch from `origin/main`. Name the branch
  `feat/`, `fix/`, `docs/`, `chore/`, `deps/`, `ci/` or `test/` followed by
  a short slug.
  ```
  git fetch origin
  git switch -c <type>/<slug> origin/main   # or EnterWorktree, then this
  ```
- Never commit to `main`, never push to `main`, never force-push.
- Stage explicit paths. Other sessions share this machine.

## 1. Do the task

- Implement the change, with tests for any behavior change. Follow the
  existing patterns: catalog JSON shape, docstring tone, and the test style
  in `tests/`.
- Before moving on, run the same gates CI runs:
  ```
  uv sync --locked --extra dev
  uv run --locked ruff check .
  uv run --locked mypy netplanner
  uv run --locked pytest -q
  ```
- When the change touches the GUI, check it in the real app with the
  `run-netplanner` skill.
- Commit with a message in the repo's style: a short `Area: what changed`
  subject, then a body that says why.

## 2. Code review agent

Spawn a **fresh** `general-purpose` agent; don't fork. `CLAUDE.md`
authorizes the spawn. Prompt:

> In the worktree `<path>` on branch `<branch>`, invoke the `code-review`
> skill at level `high` on the diff against `origin/main`. Report the
> findings only, with file, line, failure scenario, and whether you
> verified each one. Do not edit files, commit, or push.

Then:
- Fix every confirmed or plausible correctness finding, and add a test where
  one would have caught it.
- Re-run the gates and commit.
- Keep a one-line note of each finding and how it was resolved (fixed, or
  why not) for the PR body.

## 3. Security review agent

Spawn a **separate**, fresh `general-purpose` agent with this prompt:

> In the worktree `<path>` on branch `<branch>`, invoke the
> `security-review` skill on the pending changes against `origin/main`.
> Report the findings only. Do not edit files, commit, or push.

Then:
- Fix every real finding, re-run the gates and commit.
- Record the results for the PR body the same way as in step 2.
- If the agent finds a vulnerability already present on `main`, don't
  describe exploit details in the PR, issues or wiki. Follow `SECURITY.md`
  and tell the user.

## 4. Open the PR to main

```
git push -u origin <branch>
gh pr create --base main --head <branch> --title "<Area: summary>" --body-file <file>
```

The PR body has:
- A summary of the change.
- A `Closes #N` line for each issue the PR fully resolves, and `Refs #N` for
  each issue it only partly addresses. Search for related issues with
  `gh issue list --state open --search "<keywords>"`.
- A **Reviews** section with the step 2 and step 3 outcomes.
- A **Docs** section saying which Markdown files the PR updates, or why none
  needed changes.
- The attribution line from the session's system reminder.

Open the PR ready for review, not as a draft, unless the user asked for a
draft. A draft PR stops here.

## 5. Update the Markdown docs on the branch

`main` is protected. It requires the "CI passed" check and an up-to-date
branch, and admins are held to that too. A doc fix made after the merge
would need its own PR and CI cycle. So update the docs **on the PR branch
now**, once the PR number exists and can be cited:

| File | Update when |
|---|---|
| `README.md` | Features, counts, setup, or architecture changed. |
| `ROADMAP.md` | An item was completed or started. Link the resolving PR on every completed item: `([#<n>](https://github.com/christopherwc/netplanner/pull/<n>))`. |
| `userguide.md` | Anything the user sees or does changed. |
| `SECURITY.md` | Security posture, supported versions, or reporting changed. |
| `CLAUDE.md`, `.claude/skills/*` | Repo facts or this workflow changed. |

Commit these as `Docs: ...` on the branch and push. If no doc needs a
change, say so in the PR's **Docs** section.

## 6. CI until green

```
gh pr checks <n> --watch --interval 30
```

- **A check fails:**
  1. Read the failing log with `gh run view <run-id> --log-failed`.
  2. Fix the cause, never the symptom: don't skip tests, loosen gates or add
     `# noqa` / `type: ignore` without a stated reason.
  3. Run the gates locally, push, and watch again.

  You may hand a fix to a fresh `general-purpose` agent, with the failing
  log, the branch and "fix, run the gates, commit, push; don't merge."
- **The branch is behind `main`:** run `gh pr update-branch <n>` and watch
  again. The protection rule requires an up-to-date branch, and parallel
  sessions merge often.
- **Merge conflicts:** merge `origin/main` into the branch, resolve keeping
  both sides' intent, run the gates and push. Never rebase-and-force-push.
- **Retry cap:** after **3** failed fix attempts on the same failure, stop
  and report `needs input:` with the failing check and what was tried.

## 7. Merge and delete the branch

When every required check is green and the PR is up to date:

```
gh pr merge <n> --merge --delete-branch
```

- Use merge commits; that's the repo's history style.
- Never pass `--admin` or bypass protection.
- Merge only a PR this session opened, unless the user named another.
- Afterwards, record the merge SHA:
  ```
  gh pr view <n> --json mergeCommit --jq .mergeCommit.oid
  ```
- Delete any local branch you made, unless a worktree still uses it.

## 8. Update the issues

For every issue the PR touches (the `Closes`, `Refs` and related issues
found in step 4):

- **Comment** with what was resolved, citing the PR and the commit:
  `Resolved in #<n> (<sha>): <one line per item>.`
- **Tick** finished checklist items in the issue body, appending the PR to
  each: `- [x] item (#<n>)`. Use
  `gh issue edit <N> --body-file <file>`, after reading the current body
  with `gh issue view <N> --json body`.
- **Close** an issue only when everything in it is done. `Closes #N` does
  that on merge, but check that it happened. Leave partly done issues open,
  with a comment on what remains.
- Roadmap phase issues (label `roadmap`) mirror `ROADMAP.md`, so keep them
  consistent with it.

## 9. Update the GitHub wiki

```
git clone https://github.com/christopherwc/netplanner.wiki.git "$CLAUDE_JOB_DIR/tmp/wiki"
```

If the clone says the repository is not found, the wiki has never been
initialized. Skip this step and report it in your final message:
`needs input: create the first wiki page at
https://github.com/christopherwc/netplanner/wiki so agents can push to it`.
Don't let it block anything else.

Keep the wiki to these pages. Create a page if it's missing, and don't
invent others unless the user asks:

| Page | Contents |
|---|---|
| `Home.md` | What NetPlanner is, current features (mirrors the README feature list), and links to the pages below. |
| `User-Guide.md` | Kept in step with `userguide.md`. |
| `Roadmap.md` | Kept in step with `ROADMAP.md`. |
| `Changelog.md` | Newest first. Add one entry per merged PR: `- YYYY-MM-DD [#<n>](https://github.com/christopherwc/netplanner/pull/<n>) <title>: <one-line summary>`. |

Commit with `Wiki: #<n> <title>` and push to the wiki's default branch
(GitHub wikis use `master`; check with `git branch --show-current`).
The wiki has no branch protection, and pushing to it is part of this
workflow.

## 10. Report

The final message says:
- What changed, the PR link and the merge SHA.
- The review findings and how each was resolved.
- The issues updated or closed.
- The docs and wiki pages updated.
- Anything skipped and why.

End with the `result:` line, or with `needs input:` / `failed:` if a step
stopped.

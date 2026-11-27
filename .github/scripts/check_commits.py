#!/usr/bin/env python3
"""Check commit messages follow the project's git conventions.

    python .github/scripts/check_commits.py <base> <head>

checks every commit in base..head (a pull request's own commits); with
`--message FILE` it checks one message, as a commit-msg hook would.

The conventions (CLAUDE.md, the deliver skill's step 1):

- The subject is "Area: what changed": an area (a word or two naming the
  part of the project, "Catalog", "Tests", "deps"), a colon and a space,
  then the change. At most 72 characters, no trailing period, no
  leading or trailing whitespace.
- A body, if any, is separated from the subject by one blank line, and
  its lines are at most 72 characters. A line may run longer only if it
  can't be broken: one holding a URL, an indented or quoted block, or a
  trailer ("Co-Authored-By: ...").
- No work-in-progress commits: "fixup!", "squash!", "amend!", "WIP".

Git's own merge and revert subjects, and Dependabot's commits, are left
as their tools write them. Standard library only, so CI runs it without
installing anything.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

MAX_SUBJECT = 72
MAX_BODY = 72
SUBJECT = re.compile(r"^[A-Za-z][A-Za-z0-9 ./+&-]{0,30}: \S")
WIP = re.compile(r"^(fixup!|squash!|amend!|wip\b)", re.IGNORECASE)
TOOL_SUBJECTS = re.compile(r"^(Merge (pull request|branch|remote-tracking branch) |Revert \")")
TRAILER = re.compile(r"^[A-Za-z][A-Za-z-]*: \S")
BOT_AUTHORS = ("dependabot[bot]",)


def problems(message: str) -> list[str]:
    """What's wrong with one commit message; empty if nothing is."""
    lines = message.rstrip("\n").split("\n")
    subject = lines[0]
    found = []
    if TOOL_SUBJECTS.match(subject):
        return found
    if WIP.match(subject):
        found.append("work-in-progress commit: squash it before the PR merges")
    if subject != subject.strip():
        found.append("subject has leading or trailing whitespace")
    if not SUBJECT.match(subject):
        found.append('subject is not "Area: what changed"')
    if len(subject) > MAX_SUBJECT:
        found.append(f"subject is {len(subject)} characters, over {MAX_SUBJECT}")
    if subject.rstrip().endswith("."):
        found.append("subject ends with a period")
    if len(lines) > 1 and lines[1].strip():
        found.append("no blank line between the subject and the body")
    for number, line in enumerate(lines[2:], start=3):
        if len(line) <= MAX_BODY or _unbreakable(line):
            continue
        found.append(f"body line {number} is {len(line)} characters, over {MAX_BODY}")
    return found


def _unbreakable(line: str) -> bool:
    return ("://" in line or line.startswith(("    ", "\t", ">"))
            or bool(TRAILER.match(line)))


def _git(*args: str) -> str:
    return subprocess.run(["git", *args], check=True, capture_output=True,  # noqa: S603, S607
                          text=True).stdout


def check_range(base: str, head: str) -> list[str]:
    """Every problem in base..head, each prefixed with its commit."""
    report = []
    for sha in _git("rev-list", "--no-merges", f"{base}..{head}").split():
        author = _git("log", "-1", "--format=%an", sha).strip()
        if author in BOT_AUTHORS:
            continue
        message = _git("log", "-1", "--format=%B", sha)
        subject = message.split("\n", 1)[0]
        report += [f"{sha[:10]} {subject!r}: {p}" for p in problems(message)]
    return report


def main(argv: list[str]) -> int:
    if len(argv) == 2 and argv[0] == "--message":
        report = problems(Path(argv[1]).read_text(encoding="utf-8"))
    elif len(argv) == 2:
        report = check_range(*argv)
    else:
        print(__doc__, file=sys.stderr)
        return 2
    for line in report:
        print(line)
    if report:
        print(f"\n{len(report)} commit message problem(s); see CLAUDE.md for the convention."
              "\nReword with `git rebase -i` locally, or amend a single commit, "
              "then push a new branch rather than force-pushing.", file=sys.stderr)
        return 1
    print("commit messages OK")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

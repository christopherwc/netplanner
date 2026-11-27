#!/usr/bin/env python3
"""Check commit messages follow the project's git conventions.

    python .github/scripts/check_commits.py BASE HEAD
        every commit reachable from HEAD but not from BASE (a pull
        request's own commits), merges left out
    python .github/scripts/check_commits.py --message FILE
        one message, as written for `git commit -F` or as git hands it to
        a commit-msg hook (comment lines and a `-v` diff are ignored)

The conventions (CLAUDE.md, the deliver skill's step 1):

- The subject is "Area: what changed": an area of one or two words
  naming the part of the project ("Catalog", "Tests", "deps", "Plan
  menu"), a colon and a space, then the change. At most 72 characters,
  no trailing period, no leading or trailing whitespace.
- A body, if any, is separated from the subject by one blank line, and
  its lines are at most 72 characters. A line may run longer only if it
  can't be broken: a URL is what makes it long, it is an indented or
  quoted block, or it is a trailer ("Co-Authored-By: ...") in the
  message's last paragraph.
- No work in progress: no "fixup!", "squash!" or "amend!" subjects, and
  no "WIP" anywhere in the subject.

Git's own revert and reapply subjects (Revert "...", Reapply "...") are
accepted as git writes them; their bodies are still checked. Dependabot's
commits are skipped, recognised by its author name and address together.
Signing is not checked here: the main branch's ruleset enforces it.
Standard library only, so CI runs it without installing anything.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

MAX_SUBJECT = 72
MAX_BODY = 72
WORD = r"[A-Za-z][A-Za-z0-9./+&-]*"
SUBJECT = re.compile(rf"^{WORD}( {WORD})?: \S")
WIP = re.compile(r"^(fixup!|squash!|amend!)|\bWIP\b", re.IGNORECASE)
GIT_SUBJECT = re.compile(r'^(Revert|Reapply) ".+"$')
TRAILER = re.compile(r"^[A-Za-z][A-Za-z-]*: \S")
URL = re.compile(r"\S*://\S*")
SCISSORS = "# ------------------------ >8 ------------------------"
BOT = ("dependabot[bot]", "49699333+dependabot[bot]@users.noreply.github.com")


def clean(message: str) -> str:
    """The message git will record: CRLF made LF, and for a commit-msg
    hook's input, comment lines and the `git commit -v` diff dropped."""
    message = message.replace("\r\n", "\n")
    message = message.split(SCISSORS, 1)[0]
    return "\n".join(line for line in message.split("\n") if not line.startswith("#"))


def problems(message: str) -> list[str]:
    """What's wrong with one commit message; empty if nothing is."""
    lines = clean(message).strip("\n").split("\n")
    subject = lines[0]
    found = []
    if not GIT_SUBJECT.match(subject):
        if WIP.search(subject):
            found.append("work-in-progress commit: squash it before the PR merges")
        if subject != subject.strip():
            found.append("subject has leading or trailing whitespace")
        if not SUBJECT.match(subject.strip()):
            found.append('subject is not "Area: what changed" (an area of one or two words)')
        if len(subject) > MAX_SUBJECT:
            found.append(f"subject is {len(subject)} characters, over {MAX_SUBJECT}")
        if subject.rstrip().endswith("."):
            found.append("subject ends with a period")
    if len(lines) > 1 and lines[1].strip():
        found.append("no blank line between the subject and the body")
    trailers = _last_paragraph(lines)
    for number, line in enumerate(lines[2:], start=3):
        if len(line) <= MAX_BODY or _unbreakable(line, number in trailers):
            continue
        found.append(f"body line {number} is {len(line)} characters, over {MAX_BODY}")
    return found


def _last_paragraph(lines: list[str]) -> set[int]:
    """Line numbers (1-based) of the body's last paragraph, where
    trailers live."""
    numbers: set[int] = set()
    for number in range(len(lines), 2, -1):
        if not lines[number - 1].strip():
            break
        numbers.add(number)
    return numbers


def _unbreakable(line: str, in_trailers: bool) -> bool:
    if line.startswith(("    ", "\t", ">")):
        return True  # an indented or quoted block: wrapping would change it
    if in_trailers and TRAILER.match(line):
        return True
    return len(URL.sub("", line)) <= MAX_BODY  # long only because of a URL


def _git(*args: str) -> str:
    return subprocess.run(["git", *args], check=True, capture_output=True,  # noqa: S603, S607
                          text=True).stdout


def check_range(base: str, head: str) -> list[str]:
    """Every problem in the commits reachable from `head` but not from
    `base`, each prefixed with its commit. Merges are left out."""
    report = []
    for sha in _git("rev-list", "--no-merges", head, f"^{base}").split():
        name, email = _git("log", "-1", "--format=%an%n%ae", sha).strip().split("\n")
        if (name, email) == BOT:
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
              "\nReword the commits on a new branch that replaces the PR; never force-push.",
              file=sys.stderr)
        return 1
    print("commit messages OK")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

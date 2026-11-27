"""The commit-message check CI runs on every pull request
(.github/scripts/check_commits.py): the conventions in CLAUDE.md."""

from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / ".github" / "scripts" / "check_commits.py"
_spec = importlib.util.spec_from_file_location("check_commits", SCRIPT)
assert _spec and _spec.loader
check = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check)

GOOD = """Catalog: Lenovo server drives by part number

Each server's Lenovo Press guide lists its drives; the generic pools
are replaced by them.

See https://lenovopress.lenovo.com/lp1971-thinksystem-sr630-v4-server-a-very-long-url
    indented   code  blocks  can  run  past  the  limit  when  they  must  to  stay  intact
> quoted text from a review can run long as well, since it is someone else's words

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
"""


def test_a_conventional_message_passes():
    assert check.problems(GOOD) == []
    assert check.problems("Docs: fix a typo\n") == []  # a subject alone is fine
    assert check.problems("Plan menu: offer three layouts\n") == []  # a two-word area


@pytest.mark.parametrize(("message", "problem"), [
    ("fixed the thing\n", 'subject is not "Area: what changed"'),
    ("Catalog:missing space\n", 'subject is not "Area: what changed"'),
    ("This change fixes it because: reasons\n", 'subject is not "Area: what changed"'),
    ("Catalog: " + "x" * 70 + "\n", "subject is 79 characters, over 72"),
    ("Catalog: add drives.\n", "subject ends with a period"),
    (" Catalog: add drives\n", "subject has leading or trailing whitespace"),
    ("Catalog: add drives\nbody straight after\n",
     "no blank line between the subject and the body"),
    ("Catalog: add drives\n\n" + "y" * 73 + "\n", "body line 3 is 73 characters, over 72"),
    ("Catalog: add drives\n\nNote: " + "prose " * 15 + "\n\nDone.\n",
     "body line 3 is 96 characters, over 72"),  # a "Word:" line mid-body isn't a trailer
    ("Catalog: add drives\n\n" + "prose " * 15 + "see https://x.y\n",
     "body line 3 is 105 characters, over 72"),  # long without the URL too
    ("fixup! Catalog: add drives\n", "work-in-progress commit: squash it before the PR merges"),
    ("Tests: WIP on drives\n", "work-in-progress commit: squash it before the PR merges"),
    ('Revert "Catalog: add drives"\n\n' + "z" * 80 + "\n",
     "body line 3 is 80 characters, over 72"),  # a revert's body is still checked
])
def test_each_rule_names_what_is_wrong(message, problem):
    assert any(found.startswith(problem) for found in check.problems(message)), (
        check.problems(message))


@pytest.mark.parametrize("subject", [
    'Revert "Catalog: add drives"',
    'Reapply "Revert \\"Catalog: add drives\\""',
])
def test_git_s_own_revert_subjects_pass(subject):
    assert check.problems(subject + "\n") == []


def test_dependabot_style_lowercase_areas_pass():
    assert check.problems("deps: bump numpy 2.5.2 -> 2.5.5\n") == []


def test_a_hook_message_ignores_comments_crlf_and_the_verbose_diff():
    raw = ("Docs: fix a typo\r\n\r\nWhy it matters.\r\n"
           "# Please enter the commit message for your changes. Lines starting with '#'\r\n"
           f"{check.SCISSORS}\r\n"
           "diff --git a/x b/x\r\n+" + "q" * 100 + "\r\n")
    assert check.problems(raw) == []


def _git(repo: Path, *args: str) -> str:
    # Without GIT_DIR and friends, -C is what git uses: a test run from a
    # git hook mustn't reach the real repository.
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    return subprocess.run(["git", "-C", str(repo), *args], check=True,  # noqa: S603, S607
                          capture_output=True, text=True, env=env).stdout.strip()


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git; the CI container has none")
def test_a_range_reports_each_bad_commit_and_skips_merges_and_dependabot(
        tmp_path, monkeypatch, capsys):
    for key in [k for k in os.environ if k.startswith("GIT_")]:
        monkeypatch.delenv(key)
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "dev@example.invalid")
    _git(repo, "config", "user.name", "Dev")
    _git(repo, "config", "commit.gpgsign", "false")

    def commit(message: str, author: str = "Dev <dev@example.invalid>") -> str:
        (repo / "f").write_text(message)
        _git(repo, "add", "f")
        _git(repo, "commit", "-q", "--author", author, "-m", message)
        return _git(repo, "rev-parse", "HEAD")

    base = commit("Base: start")
    commit("Tests: a good one")
    commit("a bad one")
    commit("deps: bump the python-dependencies group across 1 directory with 5 updates",
           author="dependabot[bot] <49699333+dependabot[bot]@users.noreply.github.com>")
    commit("deps: an impostor claiming the bot's name to skip the check entirely, too long",
           author="dependabot[bot] <someone@example.invalid>")
    head = commit("Tests: another good one")

    monkeypatch.chdir(repo)
    assert check.main([base, head]) == 1
    out = capsys.readouterr()
    assert "'a bad one': subject is not" in out.out
    assert "an impostor" in out.out  # the bot's name alone isn't enough
    assert "good one" not in out.out and "python-dependencies" not in out.out
    assert "2 commit message problem(s)" in out.err


def test_message_mode_and_usage(tmp_path, capsys):
    good, bad = tmp_path / "good.txt", tmp_path / "bad.txt"
    good.write_text(GOOD)
    bad.write_text("nope\n")
    assert check.main(["--message", str(good)]) == 0
    assert check.main(["--message", str(bad)]) == 1
    assert check.main([]) == 2
    captured = capsys.readouterr()
    assert "commit messages OK" in captured.out
    assert "--message FILE" in captured.err  # the usage shows both forms

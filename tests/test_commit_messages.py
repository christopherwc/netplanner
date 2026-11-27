"""The commit-message check CI runs on every pull request
(.github/scripts/check_commits.py): the conventions in CLAUDE.md."""

from __future__ import annotations

import importlib.util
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
Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
"""


def test_a_conventional_message_passes():
    assert check.problems(GOOD) == []
    assert check.problems("Docs: fix a typo\n") == []  # a subject alone is fine


@pytest.mark.parametrize(("message", "problem"), [
    ("fixed the thing\n", 'subject is not "Area: what changed"'),
    ("Catalog:missing space\n", 'subject is not "Area: what changed"'),
    ("Catalog: " + "x" * 70 + "\n", "subject is 79 characters, over 72"),
    ("Catalog: add drives.\n", "subject ends with a period"),
    (" Catalog: add drives\n", "subject has leading or trailing whitespace"),
    ("Catalog: add drives\nbody straight after\n",
     "no blank line between the subject and the body"),
    ("Catalog: add drives\n\n" + "y" * 73 + "\n", "body line 3 is 73 characters, over 72"),
    ("fixup! Catalog: add drives\n", "work-in-progress commit: squash it before the PR merges"),
    ("WIP: drives\n", "work-in-progress commit: squash it before the PR merges"),
])
def test_each_rule_names_what_is_wrong(message, problem):
    assert problem in check.problems(message)


@pytest.mark.parametrize("subject", [
    "Merge pull request #116 from christopherwc/fix/driver-submenu-path",
    "Merge branch 'main' into fix/driver-submenu-path",
    'Revert "Catalog: add drives"',
])
def test_git_s_own_subjects_are_left_alone(subject):
    assert check.problems(subject + "\n") == []


def test_dependabot_style_lowercase_areas_pass():
    assert check.problems("deps: bump numpy 2.5.2 -> 2.5.5\n") == []


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True,  # noqa: S603, S607
                          capture_output=True, text=True).stdout.strip()


def test_a_range_reports_each_bad_commit_and_skips_merges_and_bots(tmp_path, capsys):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "dev@example.invalid")
    _git(repo, "config", "user.name", "Dev")
    _git(repo, "config", "commit.gpgsign", "false")

    def commit(message: str, author: str = "Dev <dev@example.invalid>") -> None:
        (repo / "f").write_text(message)
        _git(repo, "add", "f")
        _git(repo, "commit", "-q", "--author", author, "-m", message)

    commit("Base: start")
    base = _git(repo, "rev-parse", "HEAD")
    commit("Tests: a good one")
    commit("a bad one")
    commit("deps: bump the python-dependencies group across 1 directory with 5 updates",
           author="dependabot[bot] <bot@example.invalid>")
    head = _git(repo, "rev-parse", "HEAD")

    import os
    cwd = os.getcwd()
    os.chdir(repo)
    try:
        assert check.main([base, head]) == 1
    finally:
        os.chdir(cwd)
    out = capsys.readouterr()
    assert "'a bad one': subject is not \"Area: what changed\"" in out.out
    assert "Tests: a good one" not in out.out and "dependabot" not in out.out
    assert "1 commit message problem(s)" in out.err


def test_message_mode_and_usage(tmp_path, capsys):
    good, bad = tmp_path / "good.txt", tmp_path / "bad.txt"
    good.write_text(GOOD)
    bad.write_text("nope\n")
    assert check.main(["--message", str(good)]) == 0
    assert check.main(["--message", str(bad)]) == 1
    assert check.main([]) == 2
    assert "commit messages OK" in capsys.readouterr().out

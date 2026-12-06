"""The conformance corpus in tests/conformance: every case's input.netplan,
loaded and run through its area, gives the committed expected.json.

tests/conformance/README.md specifies the files. The cases are defined
in tests/conformance/generate.py, and the last test here checks that the
committed files are exactly what it writes, so neither an input nor an
expectation can drift from its definition.
"""

from __future__ import annotations

import difflib
import json
from pathlib import Path

import pytest

from netplanner.persistence.project_file import load_project
from tests.conformance import generate

ROOT = Path(__file__).parent / "conformance"
# Files that sit beside the area directories, not cases.
ROOT_FILES = {"README.md", "generate.py", "__init__.py"}
CASE_FILES = {generate.INPUT, generate.EXPECTED}


def _area_dirs(root: Path) -> list[Path]:
    return sorted(p for p in root.iterdir() if p.is_dir() and p.name != "__pycache__")


def _cases() -> list[Path]:
    return [case for area in _area_dirs(ROOT) for case in sorted(area.iterdir())]


def _diff(expected: dict, actual: dict) -> str:
    return "".join(difflib.unified_diff(
        generate.expected_text(expected).splitlines(keepends=True),
        generate.expected_text(actual).splitlines(keepends=True),
        "expected.json", "computed",
    ))


@pytest.mark.parametrize("case", _cases(), ids=lambda p: f"{p.parent.name}/{p.name}")
def test_case_gives_its_expected_result(case: Path):
    compute, _ = generate.AREAS[case.parent.name]
    expected = json.loads((case / generate.EXPECTED).read_text(encoding="utf-8"))
    note = expected.pop("known_difference", None)
    assert note is None or (isinstance(note, str) and note.strip())
    # Through JSON, as a port would compare it: 1000 equals 1000.0.
    actual = json.loads(json.dumps(compute(load_project(case / generate.INPUT))))
    assert actual == expected, f"{case.parent.name}/{case.name}:\n{_diff(expected, actual)}"


def test_every_case_has_its_two_files_and_a_known_area():
    assert {p.name for p in ROOT.iterdir() if p.is_file()} <= ROOT_FILES
    areas = _area_dirs(ROOT)
    assert {a.name for a in areas} == set(generate.AREAS)
    for area in areas:
        assert [p.name for p in area.iterdir() if not p.is_dir()] == [], area.name
        for case in area.iterdir():
            assert {p.name for p in case.iterdir()} == CASE_FILES, f"{area.name}/{case.name}"


def test_links_are_listed_in_the_file_in_plan_order():
    # The README lets a port take link order from the file.
    for case in _cases():
        doc = json.loads((case / generate.INPUT).read_text(encoding="utf-8"))
        plan = load_project(case / generate.INPUT)
        assert [lk["id"] for lk in doc["links"]] == [lk.id for lk in plan.links], case.name


def test_committed_files_are_what_the_generator_writes(tmp_path):
    generate.build(tmp_path)

    def tree(root: Path) -> dict[str, bytes]:
        return {
            f.relative_to(root).as_posix(): f.read_bytes()
            for area in _area_dirs(root) for f in sorted(area.rglob("*")) if f.is_file()
        }

    built, committed = tree(tmp_path), tree(ROOT)
    assert sorted(built) == sorted(committed), (
        "run `uv run python tests/conformance/generate.py` and commit the result"
    )
    stale = [name for name in built if built[name] != committed[name]]
    assert not stale, f"regenerate the corpus; these differ: {stale}"

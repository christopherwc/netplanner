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
import re
from pathlib import Path

import pytest

from netplanner.persistence.project_file import load_project
from tests.conformance import generate

ROOT = Path(__file__).parent / "conformance"
README = ROOT / "README.md"
# Files that sit beside the area directories, not cases.
ROOT_FILES = {"README.md", "generate.py", "__init__.py", ".gitattributes"}
CASE_FILES = {generate.INPUT, generate.EXPECTED}
# Fields of expected.json that describe the case rather than its result.
CASE_NOTES = ("known_difference", "issue")


def _area_dirs(root: Path) -> list[Path]:
    return sorted(p for p in root.iterdir() if p.is_dir() and p.name != "__pycache__")


def _cases() -> list[Path]:
    return [case for area in _area_dirs(ROOT) for case in sorted(area.iterdir())]


def _expected(case: Path) -> dict:
    return json.loads((case / generate.EXPECTED).read_text(encoding="utf-8"))


def same(a: object, b: object) -> bool:
    """JSON values equal as the README defines it: numbers by value (1 is
    1.0), but a boolean only equals a boolean, so true is not 1."""
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    if isinstance(a, int | float) and isinstance(b, int | float):
        return a == b
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(same(a[k], b[k]) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(map(same, a, b))
    return type(a) is type(b) and a == b


@pytest.mark.parametrize(("a", "b", "equal"), [
    (1, 1.0, True), (1.544, 1.544, True), (0, 0.0, True), (1000, 1000.5, False),
    (True, 1, False), (1, True, False), (False, 0, False), (False, 0.0, False),
    (True, True, True), (None, None, True), (None, 0, False), (None, False, False),
    ("1", 1, False), ("a", "a", True),
    ([1, True], [1.0, True], True), ([1, True], [1, 1], False), ([1], [1, 1], False),
    ({"a": 1}, {"a": 1.0}, True), ({"a": True}, {"a": 1}, False),
    ({"a": 1}, {"b": 1}, False), ({"a": [{"b": None}]}, {"a": [{"b": None}]}, True),
    ([], {}, False),
])
def test_same_compares_numbers_by_value_and_booleans_by_type(a, b, equal):
    assert same(a, b) is equal
    assert same(b, a) is equal


def _diff(expected: dict, actual: dict) -> str:
    return "".join(difflib.unified_diff(
        generate.expected_text(expected).splitlines(keepends=True),
        generate.expected_text(actual).splitlines(keepends=True),
        "expected.json", "computed",
    ))


@pytest.mark.parametrize("case", _cases(), ids=lambda p: f"{p.parent.name}/{p.name}")
def test_case_gives_its_expected_result(case: Path):
    compute, _ = generate.AREAS[case.parent.name]
    expected = _expected(case)
    notes = {key: expected.pop(key) for key in CASE_NOTES if key in expected}
    if notes:
        assert set(notes) == set(CASE_NOTES), "known_difference and issue go together"
        assert isinstance(notes["known_difference"], str) and notes["known_difference"].strip()
        assert type(notes["issue"]) is int and notes["issue"] > 0
    # Through JSON, as a port would compare it.
    actual = json.loads(json.dumps(compute(load_project(case / generate.INPUT))))
    assert same(actual, expected), f"{case.parent.name}/{case.name}:\n{_diff(expected, actual)}"


def test_every_case_has_its_two_files_and_a_known_area():
    assert {p.name for p in ROOT.iterdir() if p.is_file()} <= ROOT_FILES
    areas = _area_dirs(ROOT)
    assert {a.name for a in areas} == set(generate.AREAS)
    for area in areas:
        assert [p.name for p in area.iterdir() if not p.is_dir()] == [], area.name
        for case in area.iterdir():
            assert {p.name for p in case.iterdir()} == CASE_FILES, f"{area.name}/{case.name}"


def test_save_project_writes_links_in_plan_order():
    # The README lets a port take link order from a file save_project
    # wrote; the hand-written link_order case is the exception.
    checked = 0
    for case in _cases():
        if generate.hand_written(case.parent.name, case.name):
            continue
        doc = json.loads((case / generate.INPUT).read_text(encoding="utf-8"))
        plan = load_project(case / generate.INPUT)
        assert [lk["id"] for lk in doc["links"]] == [lk.id for lk in plan.links], case.name
        checked += 1
    assert checked


def test_the_link_order_case_lists_links_out_of_plan_order():
    case = ROOT / "speeds" / "link_order"
    doc = json.loads((case / generate.INPUT).read_text(encoding="utf-8"))
    in_file = [lk["id"] for lk in doc["links"]]
    in_plan = [lk["id"] for lk in _expected(case)["links"]]
    assert sorted(in_file) == sorted(in_plan) and in_file != in_plan


def _pattern(template: str) -> re.Pattern[str]:
    parts = re.split(r"\{[a-z_0-9]+\}", template)
    return re.compile("(?:.*?)".join(map(re.escape, parts)), re.DOTALL)


def test_every_validation_message_matches_a_documented_template():
    patterns = [(t, _pattern(t)) for _, t in generate.MESSAGE_TEMPLATES]
    used = set()
    for case in (ROOT / "validation").iterdir():
        for issue in _expected(case)["issues"]:
            hits = [t for t, p in patterns if p.fullmatch(issue["message"])]
            assert hits, f"{case.name}: no template for {issue['message']!r}"
            used.update(hits)
    unused = [t for _, t in generate.MESSAGE_TEMPLATES if t not in used]
    assert not unused, f"no case records these messages: {unused}"


def test_the_readme_lists_every_template_under_its_rule():
    text = README.read_text(encoding="utf-8")
    for rule, template in generate.MESSAGE_TEMPLATES:
        assert f"| {rule} | `{template}` |" in text, template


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
    assert not any(b"\r" in data for data in built.values())

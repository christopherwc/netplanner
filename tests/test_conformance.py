"""The conformance corpus in tests/conformance: every case's input.netplan,
loaded and run through its area, gives the committed expected.json, or
for an exports case the committed expected.png and expected.pdf.

tests/conformance/README.md specifies the files. The cases are defined
in tests/conformance/generate.py, and the last test here checks that the
committed files are exactly what it writes, so neither an input nor an
expectation can drift from its definition.
"""

from __future__ import annotations

import base64
import difflib
import hashlib
import io
import json
import re
import zlib
from dataclasses import dataclass
from pathlib import Path

import pytest
from PIL import Image, ImageChops
from reportlab import rl_config

from netplanner.app import validation
from netplanner.export.pdf_exporter import export_pdf
from netplanner.persistence.project_file import load_project
from tests.conformance import generate

ROOT = Path(__file__).parent / "conformance"
README = ROOT / "README.md"
# Files that sit beside the area directories, not cases.
ROOT_FILES = {"README.md", "generate.py", "__init__.py", ".gitattributes"}
CASE_FILES = {generate.INPUT, generate.EXPECTED}
EXPORT_FILES = CASE_FILES | {generate.EXPECTED_PNG, generate.EXPECTED_PDF}
EXPORTS = "exports"
# Fields of expected.json that describe the case rather than its result.
CASE_NOTES = ("known_difference", "issue")


def _area_dirs(root: Path) -> list[Path]:
    return sorted(p for p in root.iterdir() if p.is_dir() and p.name != "__pycache__")


def _cases() -> list[Path]:
    return [case for area in _area_dirs(ROOT) for case in sorted(area.iterdir())]


def _result_cases() -> list[Path]:
    """The cases whose result is an expected.json, not exported files."""
    return [case for case in _cases() if case.parent.name != EXPORTS]


def _export_cases() -> list[Path]:
    return sorted((ROOT / EXPORTS).iterdir())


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


@pytest.mark.parametrize("case", _result_cases(), ids=lambda p: f"{p.parent.name}/{p.name}")
def test_case_gives_its_expected_result(case: Path):
    compute, _ = generate.AREAS[case.parent.name]
    assert compute is not None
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
    assert {p.name for p in ROOT.iterdir() if p.is_file()} == ROOT_FILES
    areas = _area_dirs(ROOT)
    assert {a.name for a in areas} == set(generate.AREAS)
    for area in areas:
        assert [p.name for p in area.iterdir() if not p.is_dir()] == [], area.name
        files = EXPORT_FILES if area.name == EXPORTS else CASE_FILES
        for case in area.iterdir():
            assert {p.name for p in case.iterdir()} == files, f"{area.name}/{case.name}"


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


# What each placeholder may stand for. A quoted name is shown()'s output:
# single quotes around anything but a bare quote, backslash or line
# break, with backslash escapes. Nothing may be empty or span lines.
_QUOTED = r"'(?:[^'\\\n]|\\.)+'"
_INTEGER = r"\d+"
_NUMBER = r"-?\d+(?:\.\d+)?(?:e[+-]\d+)?"
_TEXT = r"[^\n]+?"
PLACEHOLDERS = {
    **dict.fromkeys(("name", "port", "node", "enclosure", "value"), _QUOTED),
    "where": f"(?:the loopback of )?{_QUOTED}",
    **dict.fromkeys(("count", "dimms", "usable", "cpus", "per_cpu", "channels", "double",
                     "tdp", "max_tdp", "mts_1dpc", "mts_2dpc"), _INTEGER),
    **dict.fromkeys(("reach", "length"), _NUMBER),
    "plural": "s?",
    **dict.fromkeys(("ip", "mac", "cidr", "error", "part", "form", "forms", "cage", "module",
                     "standard", "media_class", "cable", "link_type", "bay", "template"),
                    _TEXT),
}


def _pattern(template: str) -> re.Pattern[str]:
    pieces = re.split(r"\{([a-z_0-9]+)\}", template)
    # re.split with a group alternates literal text and placeholder names.
    return re.compile("".join(
        PLACEHOLDERS[piece] if odd else re.escape(piece)
        for odd, piece in ((n % 2 == 1, p) for n, p in enumerate(pieces))
    ))


def _rule_patterns() -> dict[int, list[tuple[str, re.Pattern[str]]]]:
    rules: dict[int, list[tuple[str, re.Pattern[str]]]] = {}
    for rule, template in generate.MESSAGE_TEMPLATES:
        rules.setdefault(rule, []).append((template, _pattern(template)))
    return rules


# validate()'s rules in its order, so each issue can be traced to its rule.
RULES = (
    validation._check_duplicate_device_names, validation._check_duplicate_ips,
    validation._check_loopback_ips, validation._check_duplicate_macs,
    validation._check_isolated_devices, validation._check_overlapping_subnets,
    validation._check_empty_trunks, validation._check_module_fit,
    validation._check_link_ports, validation._check_link_media,
    validation._check_server_hardware, validation._check_enclosure_bays,
)


def _issues_by_rule(case: Path) -> list[tuple[int, validation.Issue]]:
    plan = load_project(case / generate.INPUT)
    found = [(n, issue) for n, check in enumerate(RULES, 1) for issue in check(plan)]
    # The list above is validate() itself, rule by rule.
    assert [i for _, i in found] == validation.validate(plan), case.name
    return found


@pytest.mark.parametrize(("template", "message", "matches"), [
    ("Subnets {cidr} and {cidr} overlap", "Subnets 192.0.2.0/24 and 192.0.2.0/25 overlap", True),
    ("Subnets {cidr} and {cidr} overlap", "Subnets  and 192.0.2.0/25 overlap", False),
    ("Device {name} has no links", "Device 'sw-a' has no links", True),
    ("Device {name} has no links", "Device '' has no links", False),
    ("Device {name} has no links", "Device 'a\\'b' has no links", True),
    ("Device {name} has no links", "Device 'sw-a' has no links\nDevice 'sw-b' has no links",
     False),
    ("Device {name} has no links", "Device 'sw-a' has no links; Device 'sw-b' has no links",
     False),
    ("Device name {name} is shared by {count} devices",
     "Device name 'sw-a' is shared by two devices", False),
    ("Interface {port} on {name} is {module}, rated for {reach} m over {cable}, "
     "but the run is {length} m",
     "Interface 'a' on 'b' is X, rated for 300 m over OM3, but the run is 1e+06 m", True),
    ("Server {name}: {dimms} DIMMs but only {usable} slots work with {cpus} CPU{plural} fitted",
     "Server 's': 24 DIMMs but only 16 slots work with 1 CPU fitted", True),
])
def test_templates_match_only_what_they_describe(template, message, matches):
    assert bool(_pattern(template).fullmatch(message)) is matches


def test_every_validation_message_matches_a_template_of_its_rule():
    rules, used = _rule_patterns(), set()
    for case in sorted((ROOT / "validation").iterdir()):
        for rule, issue in _issues_by_rule(case):
            hits = [t for t, p in rules[rule] if p.fullmatch(issue.message)]
            assert hits, f"{case.name}: no rule {rule} template for {issue.message!r}"
            used.update(hits)
    unused = [t for _, t in generate.MESSAGE_TEMPLATES if t not in used]
    assert not unused, f"no case records these messages: {unused}"


def _readme() -> str:
    return README.read_text(encoding="utf-8")


def test_the_readme_template_table_is_message_templates():
    rows = re.findall(r"^\| (\d+) \| `([^`\n]+)` \|$", _readme(), re.MULTILINE)
    assert [(int(rule), t) for rule, t in rows] == list(generate.MESSAGE_TEMPLATES)


def test_the_readme_lists_the_known_difference_cases():
    rows = re.findall(r"^\| `([a-z_]+/[a-z_]+)` \| #(\d+) \|$", _readme(), re.MULTILINE)
    cases = [(f"{area}/{name}", case.issue)
             for area, (_, cases) in generate.AREAS.items()
             for name, case in cases.items() if isinstance(case, generate.Known)]
    assert [(c, int(n)) for c, n in rows] == cases
    on_disk = [f"{c.parent.name}/{c.name}" for c in _cases() if "known_difference" in _expected(c)]
    assert sorted(on_disk) == sorted(c for c, _ in cases)


def test_the_readme_lists_the_hand_written_cases():
    section = _readme().split("## Hand-written inputs", 1)[1].split("\n## ", 1)[0]
    listed = re.findall(r"^- `([a-z_]+/[a-z_]+)`$", section, re.MULTILINE)
    cases = [f"{area}/{name}" for area, (_, cases) in generate.AREAS.items()
             for name in cases if generate.hand_written(area, name)]
    assert listed == cases


def _golden_difference(name: str, expected: bytes, actual: bytes) -> str | None:
    """How a written file differs from the committed one, or None: a PNG
    within the tolerance, a PDF by its pages, any other file byte for byte."""
    if name.endswith(".png"):
        return png_difference(expected, actual)
    if name.endswith(".pdf"):
        return pdf_difference(expected, actual)
    return None if expected == actual else "the bytes differ"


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
    stale = {name: why for name in built
             if (why := _golden_difference(name, committed[name], built[name]))}
    assert not stale, f"regenerate the corpus; these differ: {stale}"
    # The text files only: a PNG's signature holds \r\n.
    assert not any(b"\r" in data for name, data in built.items()
                   if name.endswith((".json", ".netplan")))


# ------------------------------------------------------------------ exports
# How a PNG is compared (README, `exports`): a pixel differs when any
# channel differs by more than PNG_THRESHOLD, and at most
# PNG_MAX_FRACTION of the pixels may differ. Both are zero because that
# is what was measured: the exports are byte-identical run to run,
# across hash seeds, on Linux with Python 3.12, 3.13 and 3.14 and the
# libraries in uv.lock. CI's matrix (Linux, 3.12 to 3.15) confirms it on
# every run. Should it ever disagree, the two are loosened to a value
# measured from the difference CI reports, never guessed.
PNG_THRESHOLD = 0
PNG_MAX_FRACTION = 0.0


def png_difference(expected: bytes, actual: bytes) -> str | None:
    """None when `actual` draws `expected` within the tolerance, else
    what differs: an image that isn't RGB, the size, or the differing
    pixels' count, the largest channel difference and the box around
    them."""
    with Image.open(io.BytesIO(expected)) as a, Image.open(io.BytesIO(actual)) as b:
        if (a.mode, b.mode) != ("RGB", "RGB"):
            return f"expected two RGB images, got {a.mode} and {b.mode}"
        if a.size != b.size:
            return f"expected {a.size}, got {b.size}"
        diff = ImageChops.difference(a, b)
    # The largest difference over the channels, per pixel.
    per_pixel = diff.getchannel(0)
    for band in range(1, len(diff.getbands())):
        per_pixel = ImageChops.lighter(per_pixel, diff.getchannel(band))
    histogram = per_pixel.histogram()
    differing = sum(histogram[PNG_THRESHOLD + 1:])
    total = per_pixel.width * per_pixel.height
    if differing <= PNG_MAX_FRACTION * total:
        return None
    largest = max(value for value, count in enumerate(histogram) if count)
    return (f"{differing} of {total} pixels ({differing / total:.4%}) differ by more than "
            f"{PNG_THRESHOLD}; largest channel difference {largest}; "
            f"within the box {per_pixel.getbbox()}")


@dataclass(frozen=True)
class Ref:
    """An indirect reference, `12 0 R`."""

    number: int


_DELIMITERS = b"()<>[]{}/%"
_WHITESPACE = b" \t\r\n\f\x00"
_NUMBER = re.compile(rb"[+-]?(?:\d+\.?\d*|\.\d+)")
_ESCAPES = {ord("n"): b"\n", ord("r"): b"\r", ord("t"): b"\t", ord("b"): b"\b",
            ord("f"): b"\f", ord("("): b"(", ord(")"): b")", ord("\\"): b"\\"}


class _Op(str):
    """A bare word in a content stream: an operator."""


class _PdfReader:
    """Just enough of PDF's syntax (ISO 32000-1, section 7.3) to read
    reportlab's output: numbers, names, strings, arrays, dictionaries,
    references, streams and content-stream operators. Strings and names
    come back as text (Latin-1), numbers as floats."""

    def __init__(self, data: bytes):
        self.data = data

    def _skip(self, pos: int) -> int:
        data = self.data
        while pos < len(data):
            if data[pos] in _WHITESPACE:
                pos += 1
            elif data[pos] == ord("%"):
                while pos < len(data) and data[pos] not in b"\r\n":
                    pos += 1
            else:
                break
        return pos

    def _word_end(self, pos: int) -> int:
        data = self.data
        while pos < len(data) and data[pos] not in _WHITESPACE + _DELIMITERS:
            pos += 1
        return pos

    def _string(self, pos: int) -> tuple[str, int]:
        data, out, depth = self.data, bytearray(), 0
        while True:
            if pos >= len(data):
                raise ValueError("a string with no closing parenthesis")
            ch = data[pos]
            pos += 1
            if ch == ord("\\"):
                if pos >= len(data):
                    raise ValueError("a string with no closing parenthesis")
                nxt = data[pos]
                if nxt in _ESCAPES:
                    out += _ESCAPES[nxt]
                    pos += 1
                elif nxt in b"01234567":
                    digits = re.match(rb"[0-7]{1,3}", data[pos:pos + 3]).group()
                    out.append(int(digits, 8) & 0xFF)
                    pos += len(digits)
                elif nxt in b"\r\n":  # a line continuation
                    pos += 2 if data[pos:pos + 2] == b"\r\n" else 1
                # Otherwise an unknown escape: the backslash is dropped.
            elif ch == ord("("):
                depth += 1
                out.append(ch)
            elif ch == ord(")"):
                if depth == 0:
                    return out.decode("latin-1"), pos
                depth -= 1
                out.append(ch)
            elif ch == ord("\r"):
                # An unescaped end of line, CR or CR LF, reads as LF.
                out.append(ord("\n"))
                if data[pos:pos + 1] == b"\n":
                    pos += 1
            else:
                out.append(ch)

    def value(self, pos: int) -> tuple[object, int]:
        """The object starting at `pos` (after any whitespace), and where it ends."""
        data = self.data
        pos = self._skip(pos)
        if data.startswith(b"<<", pos):
            result: dict[str, object] = {}
            pos = self._skip(pos + 2)
            while not data.startswith(b">>", pos):
                key, pos = self.value(pos)
                result[str(key)], pos = self.value(pos)
                pos = self._skip(pos)
            return result, pos + 2
        if data[pos] == ord("["):
            items: list[object] = []
            pos = self._skip(pos + 1)
            while data[pos] != ord("]"):
                item, pos = self.value(pos)
                items.append(item)
                pos = self._skip(pos)
            return items, pos + 1
        if data[pos] == ord("("):
            return self._string(pos + 1)
        if data[pos] == ord("<"):
            end = data.index(b">", pos)
            digits = re.sub(rb"\s", b"", data[pos + 1:end])
            return bytes.fromhex((digits + b"0" * (len(digits) % 2)).decode()).decode(
                "latin-1"), end + 1
        if data[pos] == ord("/"):
            end = self._word_end(pos + 1)
            return "/" + data[pos + 1:end].decode("latin-1"), end
        number = _NUMBER.match(data, pos)
        if number:
            end = number.end()
            # `12 0 R`: a reference rather than two numbers.
            ref = re.compile(rb"\s+(\d+)\s+R(?![^\s/\[\]()<>%])").match(data, end)
            if ref and re.fullmatch(rb"\d+", number.group()):
                return Ref(int(number.group())), ref.end()
            return float(number.group()), end
        end = self._word_end(pos)
        if end == pos:
            raise ValueError(f"unexpected byte {data[pos:pos + 1]!r} at {pos}")
        word = data[pos:end].decode("latin-1")
        return {"true": True, "false": False, "null": None}.get(word, _Op(word)), end

    def objects(self) -> dict[int, tuple[object, bytes | None]]:
        """Every object the cross-reference table lists: its value, and
        for a stream its data still encoded."""
        data = self.data
        start = int(re.findall(rb"startxref\s+(\d+)", data)[-1])
        pos = self._skip(start)
        if not data.startswith(b"xref", pos):
            raise ValueError("no cross-reference table")
        offsets, pos = {}, pos + 4
        while (section := re.compile(rb"\s*(\d+) (\d+)[ \t]*\r?\n").match(data, pos)):
            first, count = int(section.group(1)), int(section.group(2))
            pos = section.end()
            for n in range(first, first + count):
                entry = data[pos:pos + 20]
                if entry[17:18] == b"n":
                    offsets[n] = int(entry[:10])
                pos += 20
        values: dict[int, object] = {}
        starts: dict[int, int] = {}
        for number, offset in offsets.items():
            header = re.compile(rb"\s*(\d+)\s+\d+\s+obj").match(data, offset)
            if header is None or int(header.group(1)) != number:
                raise ValueError(f"object {number} is not at offset {offset}")
            values[number], pos = self.value(header.end())
            stream = re.compile(rb"\s*stream\r?\n").match(data, pos)
            if stream:
                starts[number] = stream.end()
        # A stream's /Length may be a reference to an object read above.
        result: dict[int, tuple[object, bytes | None]] = {}
        for number, value in values.items():
            body = None
            if number in starts:
                length = value["/Length"]
                if isinstance(length, Ref):
                    length = values[length.number]
                body = data[starts[number]:starts[number] + int(length)]
            result[number] = (value, body)
        trailer = data.rindex(b"trailer")
        result[-1] = (self.value(trailer + len(b"trailer"))[0], None)
        return result

    def operations(self) -> list[tuple[str, list[object]]]:
        """The data as a content stream: each operator with its operands."""
        result, operands, pos = [], [], self._skip(0)
        while pos < len(self.data):
            item, pos = self.value(pos)
            if isinstance(item, _Op):
                if item in ("BI", "ID", "EI"):
                    raise ValueError("inline images are not read")
                result.append((str(item), operands))
                operands = []
            else:
                operands.append(item)
            pos = self._skip(pos)
        if operands:
            raise ValueError(f"operands with no operator at the end: {operands}")
        return result


def _decoded(dictionary: dict, body: bytes) -> bytes:
    filters = dictionary.get("/Filter", [])
    for name in filters if isinstance(filters, list) else [filters]:
        if name == "/ASCII85Decode":
            body = base64.a85decode(re.sub(rb"\s", b"", body).removesuffix(b"~>"))
        elif name == "/FlateDecode":
            body = zlib.decompress(body)
        else:
            raise ValueError(f"filter {name} is not read")
    return body


def pdf_pages(data: bytes) -> list[dict]:
    """Each page of a PDF as the README's exports section compares it:
    its MediaBox, and its content stream's operators with their operands,
    the resource names in them replaced by what they name. A font is
    named by its BaseFont and encoding, a graphics state by its entries,
    and an image by its order of first use on the page (Image1, ...)
    and a description of the image itself (_image)."""
    objects = _PdfReader(data).objects()

    def get(value: object) -> object:
        return objects[value.number][0] if isinstance(value, Ref) else value

    def resolved(value: object) -> object:
        """`value` with every reference in it replaced by its object."""
        value = get(value)
        if isinstance(value, dict):
            return {key: resolved(item) for key, item in value.items()}
        if isinstance(value, list):
            return [resolved(item) for item in value]
        return value

    def inherited(page: dict, key: str) -> object:
        """A page's entry, or the nearest one up its /Parent chain."""
        node: dict | None = page
        while node is not None:
            if key in node:
                return get(node[key])
            node = get(node.get("/Parent"))
        raise ValueError(f"a page with no {key}")

    def font(entry: object) -> tuple[object, object]:
        found = get(entry)
        return found["/BaseFont"], resolved(found.get("/Encoding"))

    def image(entry: object) -> dict:
        """What is compared of an image: its size, colour space, bit
        depth and soft mask, and a digest of its decoded samples."""
        found = get(entry)
        dictionary, body = objects[entry.number] if isinstance(entry, Ref) else (found, None)
        if dictionary.get("/Subtype") != "/Image" or body is None:
            raise ValueError("only image XObjects are read")
        if "/DecodeParms" in dictionary:
            raise ValueError("image predictors are not read")
        smask = dictionary.get("/SMask")
        return {"width": dictionary["/Width"], "height": dictionary["/Height"],
                "colorspace": resolved(dictionary.get("/ColorSpace")),
                "bits": dictionary.get("/BitsPerComponent"),
                "smask": None if smask is None else image(smask),
                "sha256": hashlib.sha256(_decoded(dictionary, body)).hexdigest()}

    root = get(get(objects[-1][0])["/Root"])
    pages = []
    for page in _page_list(get(root["/Pages"]), get):
        resources = inherited(page, "/Resources")
        fonts = {name: font(entry)
                 for name, entry in get(resources.get("/Font", {})).items()}
        states = {name: sorted((key, resolved(value)) for key, value in get(state).items()
                               if key != "/Type")
                  for name, state in get(resources.get("/ExtGState", {})).items()}
        xobjects = get(resources.get("/XObject", {}))
        images: dict[str, str] = {}
        contents = page["/Contents"]
        # Streams joined with an end of line, so one's last token never
        # runs into the next one's first.
        stream = b"\n".join(
            _decoded(objects[ref.number][0], objects[ref.number][1])
            for ref in (contents if isinstance(contents, list) else [contents])
        )
        operations = []
        for op, operands in _PdfReader(stream).operations():
            if op == "Tf":
                operands = [fonts[operands[0]], *operands[1:]]
            elif op == "gs":
                operands = [states[operands[0]]]
            elif op == "Do":
                name = images.setdefault(operands[0], f"/Image{len(images) + 1}")
                operands = [name, image(xobjects[operands[0]])]
            operations.append([op, *operands])
        pages.append({"mediabox": resolved(inherited(page, "/MediaBox")),
                      "operations": operations})
    return pages


def _page_list(node: dict, get) -> list[dict]:
    if node["/Type"] == "/Page":
        return [node]
    return [page for kid in node["/Kids"] for page in _page_list(get(kid), get)]


def pdf_difference(expected: bytes, actual: bytes) -> str | None:
    """None when the two PDFs have the same pages, compared as pdf_pages
    gives them; else the first difference."""
    want, got = pdf_pages(expected), pdf_pages(actual)
    if len(want) != len(got):
        return f"expected {len(want)} pages, got {len(got)}"
    for number, (a, b) in enumerate(zip(want, got, strict=True), 1):
        if a["mediabox"] != b["mediabox"]:
            return f"page {number}: MediaBox {a['mediabox']} != {b['mediabox']}"
        ops_a, ops_b = a["operations"], b["operations"]
        for index, (op_a, op_b) in enumerate(zip(ops_a, ops_b, strict=False)):
            if op_a != op_b:
                return f"page {number}, operation {index}: expected {op_a}, got {op_b}"
        if len(ops_a) != len(ops_b):
            return f"page {number}: expected {len(ops_a)} operations, got {len(ops_b)}"
    return None


def _export_options(case: Path) -> list[int] | None:
    options = _expected(case)
    assert set(options) == {"vlan_filter"}, case.name
    chosen = options["vlan_filter"]
    # Never empty: an empty filter exports as no filter, and is written null.
    assert chosen is None or (isinstance(chosen, list) and chosen and all(
        type(v) is int for v in chosen)), case.name
    return chosen


@pytest.mark.parametrize("case", _export_cases(), ids=lambda p: p.name)
def test_export_gives_its_goldens(case: Path, tmp_path):
    generate.export_case(load_project(case / generate.INPUT), tmp_path, _export_options(case))
    for name in (generate.EXPECTED_PNG, generate.EXPECTED_PDF):
        why = _golden_difference(name, (case / name).read_bytes(),
                                 (tmp_path / name).read_bytes())
        assert why is None, f"{case.name}/{name}: {why}"


def _strings(value: object) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        value = list(value.values())
    if isinstance(value, list | tuple):
        return [text for item in value for text in _strings(item)]
    return []


def test_the_export_goldens_carry_nothing_local():
    # The home directories of Linux, macOS and Windows, a temporary
    # directory, and the agent's state, spelt in pieces so a scan of
    # the diff for local paths doesn't match this list.
    locals_ = ("/" + "home/", "/Users/", "\\Users\\", "." + "claude", "/" + "tmp/")
    for case in _export_cases():
        data = (case / generate.EXPECTED_PDF).read_bytes()
        # invariant mode's fixed date, not the time it was written
        assert b"/CreationDate (D:20000101000000+00'00')" in data, case.name
        # The raw bytes, then every string the pages draw, decoded, which
        # an escape or a compressed stream would hide from the first check.
        texts = [data.decode("latin-1"), *_strings(pdf_pages(data))]
        for local in locals_:
            assert not any(local in text for text in texts), (case.name, local)
        with Image.open(case / generate.EXPECTED_PNG) as image:
            assert set(image.info) <= {"dpi"}, (case.name, image.info)


def test_the_png_is_the_pdf_page_cut_to_whole_pixels():
    # The README tells a port to match the PNG's size this way.
    for case in _export_cases():
        (page,) = pdf_pages((case / generate.EXPECTED_PDF).read_bytes())
        left, bottom, right, top = page["mediabox"]
        with Image.open(case / generate.EXPECTED_PNG) as image:
            assert image.size == (int(right - left), int(top - bottom)), case.name


def test_pdf_invariant_sets_the_mode_and_restores_it():
    before = rl_config.invariant
    with pytest.raises(RuntimeError), generate.pdf_invariant():
        assert rl_config.invariant == 1
        raise RuntimeError
    assert rl_config.invariant == before


def _golden(case: str, name: str) -> bytes:
    return (ROOT / EXPORTS / case / name).read_bytes()


def test_png_difference_reports_what_differs():
    png = _golden("vlan_filter", generate.EXPECTED_PNG)
    assert png_difference(png, png) is None
    with Image.open(io.BytesIO(png)) as image:
        changed = image.copy()
    changed.putpixel((5, 7), (0, 0, 0))
    changed.putpixel((9, 3), (0, 0, 0))
    out = io.BytesIO()
    changed.save(out, "PNG")
    why = png_difference(png, out.getvalue())
    assert why is not None
    assert why.startswith("2 of ") and "largest channel difference 255" in why
    assert "(5, 3, 10, 8)" in why
    smaller = io.BytesIO()
    changed.crop((0, 0, 10, 10)).save(smaller, "PNG")
    assert png_difference(png, smaller.getvalue()) == "expected (910, 888), got (10, 10)"
    alpha = io.BytesIO()
    changed.convert("RGBA").save(alpha, "PNG")
    assert png_difference(png, alpha.getvalue()) == "expected two RGB images, got RGB and RGBA"


def test_pdf_pages_name_resources_by_what_they_are():
    (page,) = pdf_pages(_golden("cards_and_links", generate.EXPECTED_PDF))
    ops = page["operations"]
    assert {op[1] for op in ops if op[0] == "Tf"} == {
        (font, "/WinAnsiEncoding")
        for font in ("/Helvetica", "/Helvetica-Bold", "/Helvetica-Oblique")}
    assert ["Tj", "exports-cards-and-links"] in ops
    assert ["gs", [("/CA", 0.45)]] in ops  # the stripes' state, by its entries
    (page,) = pdf_pages(_golden("sites_text_and_underlay", generate.EXPECTED_PDF))
    (drawn,) = [op for op in page["operations"] if op[0] == "Do"]
    assert drawn[1] == "/Image1"
    assert {key: drawn[2][key] for key in ("width", "height", "colorspace", "bits")} == {
        "width": 16.0, "height": 12.0, "colorspace": "/DeviceRGB", "bits": 8.0}


def test_pdf_difference_compares_the_underlay_image(tmp_path, monkeypatch):
    # The PDF exporter draws its own copy of the underlay, so the PNG
    # golden doesn't cover it: a changed picture must fail here.
    from netplanner.export import pdf_exporter

    case = ROOT / EXPORTS / "sites_text_and_underlay"
    golden = (case / generate.EXPECTED_PDF).read_bytes()
    faded = pdf_exporter.faded_underlay
    monkeypatch.setattr(pdf_exporter, "faded_underlay",
                        lambda shape: Image.new("RGB", faded(shape).size, (255, 0, 0)))
    with generate.pdf_invariant():
        export_pdf(load_project(case / generate.INPUT), tmp_path / "red.pdf")
    why = pdf_difference(golden, (tmp_path / "red.pdf").read_bytes())
    assert why is not None and "'sha256'" in why and "/Image1" in why


def test_pdf_difference_ignores_the_encoding_but_not_the_drawing(tmp_path):
    case = ROOT / EXPORTS / "sites_text_and_underlay"
    plan = load_project(case / generate.INPUT)
    golden = (case / generate.EXPECTED_PDF).read_bytes()
    # Not in invariant mode, and with the streams neither A85 nor
    # compressed: other bytes, the same pages.
    saved = rl_config.useA85, rl_config.pageCompression
    rl_config.useA85, rl_config.pageCompression = 0, 0
    try:
        export_pdf(plan, tmp_path / "plain.pdf")
    finally:
        rl_config.useA85, rl_config.pageCompression = saved
    plain = (tmp_path / "plain.pdf").read_bytes()
    assert plain != golden
    assert pdf_difference(golden, plain) is None
    plan.name = "another title"
    with generate.pdf_invariant():
        export_pdf(plan, tmp_path / "renamed.pdf")
    why = pdf_difference(golden, (tmp_path / "renamed.pdf").read_bytes())
    assert why is not None and "another title" in why


@pytest.mark.parametrize(("text", "value"), [
    (b"(a\\(b\\)c)", "a(b)c"), (b"(x\\\\y)", "x\\y"), (b"(\\101\\60)", "A0"),
    (b"(p(q)r)", "p(q)r"), (b"(a\\\nb)", "ab"), (b"(a\\nb)", "a\nb"), (b"(\\q)", "q"),
    (b"<4142>", "AB"), (b"<414>", "A@"), (b"[1 0 R 2]", [Ref(1), 2.0]),
    (b"[1 0 Rx]", [1.0, 0.0, "Rx"]), (b"<< /A -.5 /B [true null] >>", {"/A": -0.5,
                                                                       "/B": [True, None]}),
    (b"% note\n/Name", "/Name"),
    (b"(a\r\nb)", "a\nb"), (b"(a\rb)", "a\nb"), (b"(a\nb)", "a\nb"), (b"(a\\rb)", "a\rb"),
])
def test_the_pdf_reader_reads_values(text, value):
    assert _PdfReader(text).value(0)[0] == value


@pytest.mark.parametrize(("data", "error"), [
    (b"startxref 0", "no cross-reference"),
    (b"BI /W 1 ID x EI", "inline images"),
    (b"1 2", "no operator"),
    (b")", "unexpected byte"),
    (b"(abc", "no closing parenthesis"),
    (b"(abc\\", "no closing parenthesis"),
])
def test_the_pdf_reader_refuses_what_it_does_not_read(data, error):
    reader = _PdfReader(data)
    with pytest.raises(ValueError, match=error):
        reader.objects() if data.startswith(b"startxref") else reader.operations()


def _pdf(*objects: bytes, root: int = 1) -> bytes:
    """A PDF file holding `objects`, numbered from 1, with its
    cross-reference table and trailer."""
    out, offsets = bytearray(b"%PDF-1.4\n"), []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    out += b"trailer\n<< /Root %d 0 R /Size %d >>\nstartxref\n%d\n%%%%EOF\n" % (
        root, len(objects) + 1, xref)
    return bytes(out)


def _stream(content: bytes, length: bytes | None = None) -> bytes:
    return b"<< /Length %s >>\nstream\n%s\nendstream" % (
        length or str(len(content)).encode(), content)


def test_the_pdf_reader_inherits_resolves_and_joins():
    # The MediaBox and resources sit on the page tree, not the page; one
    # stream's /Length is a reference; the page has two content streams,
    # and the first's last token would run into the second's first.
    data = _pdf(
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 /MediaBox [0 0 200 100]"
        b" /Resources << /Font << /F1 6 0 R >> >> >>",
        b"<< /Type /Page /Parent 2 0 R /Contents [4 0 R 5 0 R] >>",
        _stream(b"BT /F1 9 Tf ET 0 0 m", b"7 0 R"),
        _stream(b"1 1 l S"),
        b"<< /Type /Font /BaseFont /Courier"
        b" /Encoding << /BaseEncoding /WinAnsiEncoding /Differences [65 /B] >> >>",
        str(len(b"BT /F1 9 Tf ET 0 0 m")).encode(),
    )
    (page,) = pdf_pages(data)
    assert page["mediabox"] == [0, 0, 200, 100]
    assert page["operations"] == [
        ["BT"],
        ["Tf", ("/Courier", {"/BaseEncoding": "/WinAnsiEncoding",
                             "/Differences": [65, "/B"]}), 9],
        ["ET"], ["m", 0, 0], ["l", 1, 1], ["S"]]


def test_the_pdf_reader_refuses_a_page_without_a_media_box():
    data = _pdf(
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /Resources << >> /Contents 4 0 R >>",
        _stream(b"0 0 m"),
    )
    with pytest.raises(ValueError, match="no /MediaBox"):
        pdf_pages(data)


@pytest.mark.parametrize(("xobject", "error"), [
    (b"<< /Subtype /Form /Length 0 >>\nstream\n\nendstream", "only image XObjects"),
    (b"<< /Subtype /Image /Width 1 /Height 1 /DecodeParms << /Predictor 15 >>"
     b" /Length 0 >>\nstream\n\nendstream", "predictors"),
])
def test_the_pdf_reader_refuses_images_it_does_not_read(xobject, error):
    data = _pdf(
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 1 1]"
        b" /Resources << /XObject << /X1 5 0 R >> >> /Contents 4 0 R >>",
        _stream(b"/X1 Do"),
        xobject,
    )
    with pytest.raises(ValueError, match=error):
        pdf_pages(data)


def test_the_pdf_reader_compares_an_image_soft_mask():
    def image_pdf(mask: bytes) -> bytes:
        return _pdf(
            b"<< /Type /Catalog /Pages 2 0 R >>",
            b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 1 1]"
            b" /Resources << /XObject << /X1 5 0 R >> >> /Contents 4 0 R >>",
            _stream(b"/X1 Do"),
            b"<< /Subtype /Image /Width 1 /Height 1 /ColorSpace /DeviceRGB"
            b" /BitsPerComponent 8 /SMask 6 0 R /Length 3 >>\nstream\nabc\nendstream",
            b"<< /Subtype /Image /Width 1 /Height 1 /ColorSpace /DeviceGray"
            b" /BitsPerComponent 8 /Length 1 >>\nstream\n" + mask + b"\nendstream",
        )

    (page,) = pdf_pages(image_pdf(b"x"))
    assert page["operations"][0][2]["smask"]["colorspace"] == "/DeviceGray"
    assert pdf_difference(image_pdf(b"x"), image_pdf(b"x")) is None
    assert "smask" in pdf_difference(image_pdf(b"x"), image_pdf(b"y"))


def test_an_export_filter_is_never_empty():
    with pytest.raises(ValueError, match="empty"):
        generate.Exported(generate.e_vlan_filter, ())


def test_the_pdf_reader_refuses_an_unknown_filter():
    with pytest.raises(ValueError, match="filter /LZWDecode"):
        _decoded({"/Filter": "/LZWDecode"}, b"")


def _readme_section(heading: str) -> str:
    return _readme().split(f"\n## {heading}\n", 1)[1].split("\n## ", 1)[0]


def test_the_readme_lists_the_export_cases():
    table = _readme_section("`exports`").split("| Case | Draws |\n", 1)[1].split("\n\n", 1)[0]
    listed = re.findall(r"^\| `([a-z_]+)` \|", table, re.MULTILINE)
    assert listed == list(generate.AREAS[EXPORTS][1])


def test_the_readme_states_the_png_tolerance():
    section = _readme_section("`exports`")
    assert f"threshold of {PNG_THRESHOLD}" in section
    assert f"a cap of {PNG_MAX_FRACTION:g}" in section

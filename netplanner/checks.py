"""Field checks for plan objects read back from storage.

A plan comes back from JSON, in a .netplan file or the database, as
plain dicts. Building an entity with Entity(**data) checks nothing, so a
hand-edited or corrupt file with "x": "10" or "color": "red" loaded
cleanly and then crashed whatever first did arithmetic with the field:
the canvas, a card, the Hardware tab, the PNG exporter.

These checks run as each object is rebuilt. Each raises CheckError, a
ValueError naming the object and the field, and both loaders already
report a ValueError as a malformed plan rather than letting it escape. Numbers
are checked with plain comparisons, never a float conversion, so NaN,
infinity and a 400-digit integer are simply out of range rather than an
OverflowError.

The equipment catalog's loader (netplanner/domain/catalog) uses the
same checks and bounds on its JSON files, so a device placed from the
catalog always saves a plan that opens again. That is why this module
sits beside the layers rather than in one of them, and imports nothing
from netplanner at run time and nothing beyond the standard library:
the domain layer and persistence both depend on it, and it depends on
neither (#288; tests/test_layering.py holds it to that).
netplanner.persistence.checks is an alias for it, and both addresses
stay supported.
"""
from __future__ import annotations

import bisect
import itertools
import json
import os
import re
import traceback
import unicodedata
from collections.abc import Collection, Iterator
from contextlib import contextmanager
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from netplanner.domain.entities import Link
    from netplanner.domain.model import NetworkPlan

# The directory holding the netplanner package: failure_summary names
# the innermost frame under it. Paths are resolved with os.path.realpath,
# not Path.resolve: on Python 3.12 that also calls Path.stat, and a
# failure report shouldn't depend on anything that can raise.
_SOURCE_ROOT = Path(os.path.realpath(__file__)).parent.parent
_PACKAGE_DIR = _SOURCE_ROOT / "netplanner"

# How much of an error's own text a load or database failure quotes,
# when the text isn't one of the checks' own (see reason).
REASON_LIMIT = 60
# How much of a name a window title shows (see escaped).
TITLE_NAME_MAX = 60
# How much of a file path a log line or message shows (see path_text):
# a real path fits whole.
PATH_LIMIT = 200


class CheckError(ValueError):
    """A stored field these checks refuse.

    Its message is written here: it names the object and the field and
    quotes the value through shown(), so it is already short and can be
    quoted whole, unlike an error raised elsewhere (see reason).
    """

class LocatedError(CheckError):
    """A CheckError whose message starts with where it happened (see located)."""


# Far past anything drawn on a canvas, and small enough that sums of
# coordinates and sizes stay ordinary floats.
MAX_COORD = 10_000_000

# Far past any real server (a few hundred drives, a few hundred cores
# per CPU, a 1 PB drive), and small enough that the card's totals
# (quantity x size) stay ordinary floats instead of overflowing.
MAX_COUNT = 100_000
MAX_CAPACITY_GB = 1_000_000

# The port editor's ceiling: it takes up to 1,000,000 in Gbps. Anything
# the app lets you save has to load again, so the check can't be any
# tighter; it is still small enough that sums stay ordinary floats. The
# link dialog's field shares it, so it can show any figure a plan holds.
MAX_SPEED_MBPS = 1_000_000_000
# The Link dialog offers up to 200 km; this leaves room for older plans.
MAX_LENGTH_M = 1_000_000
# Far past any optical band (1675 nm is the top of the U band).
MAX_WAVELENGTH_NM = 100_000

# A date as YYYY-MM-DD, ASCII digits only. Matched whole (fullmatch); the
# published catalog schemas carry it as ^...$.
DATE_PATTERN = "[0-9]{4}-[0-9]{2}-[0-9]{2}"
_DATE = re.compile(DATE_PATTERN)

_HEX_COLOR = re.compile(r"#[0-9a-fA-F]{6}")

# A character other than the ones str.strip() removes: the ASCII
# whitespace, the four information separators \x1c to \x1f, NEL and the
# Unicode spaces. Spelled out rather than written \S, which means
# something slightly different in each regex engine, so the published
# schema can carry the very same pattern for a plan id that isn't blank.
# The class holds the characters themselves rather than \uXXXX regex
# escapes, which some engines (Go's RE2) don't accept.
NOT_BLANK_PATTERN = (
    "[^\t-\r\x1c- \x85\xa0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000]"
)
_NOT_BLANK = re.compile(NOT_BLANK_PATTERN)

# A lone UTF-16 surrogate code point. JSON's \u escapes can spell one,
# but it isn't a character, so a string holding one isn't valid Unicode
# text and can't be written out as UTF-8 again.
_SURROGATE = re.compile("[\ud800-\udfff]")


def is_blank(text: str) -> bool:
    """True if `text` holds nothing but the characters str.strip() removes."""
    return _NOT_BLANK.search(text) is None


def check_unicode(what: str, text: str) -> None:
    """`text` is valid Unicode text: it holds no lone surrogate code point."""
    if _SURROGATE.search(text):
        raise CheckError(f"{what} is not valid Unicode text: {shown(text)}")


def strict_object(pairs: list[tuple[str, object]]) -> dict:
    """An object_pairs_hook for json.loads: no key appears twice, and
    every key and string is valid Unicode text.

    json.loads keeps the last of a repeated key, other parsers the first
    or both, so a file with one would read differently in another tool.
    Objects nested in the values have been through this hook already;
    strings in the values, and in lists at any depth, are checked here.
    """
    data: dict = {}
    for key, value in pairs:
        check_unicode("a JSON object key", key)
        if key in data:
            raise CheckError(f"a JSON object repeats the key {shown(key)}")
        _check_strings(key, value)
        data[key] = value
    return data


def _check_strings(key: str, value: object) -> None:
    """Every string in `value`, or in its lists at any depth, is valid text."""
    pending = [value]
    while pending:
        item = pending.pop()
        if isinstance(item, str):
            check_unicode(f"a string under the key {shown(key)}", item)
        elif isinstance(item, list):
            pending.extend(item)


def check_all_text(what: str, value: object) -> None:
    """Every key and string in `value`, at any depth, is valid Unicode text.

    The database's counterpart of strict_object, which checks a .netplan
    file as it is parsed: a plan read back from either must be one that
    can be written out again.
    """
    pending = [value]
    while pending:
        item = pending.pop()
        if isinstance(item, str):
            check_unicode(f"a string in {what}", item)
        elif isinstance(item, list):
            pending.extend(item)
        elif isinstance(item, dict):
            for key, sub in item.items():
                check_unicode(f"a key in {what}", key)
                pending.append(sub)


# What is escaped, so no part of a name or path can hide, split,
# reorder, pad out or overprint the text around it (#129, #136, #271):
# - controls, formatting (zero-width and bidi controls among them; ZWJ
#   and ZWNJ are kept, as emoji and some scripts need them), line and
#   paragraph separators, private-use, surrogate and unassigned code
#   points. Other spaces (a no-break space, the narrow one macOS puts in
#   a screenshot's name) are kept, as text a user typed;
# - characters that draw as blank though they are letters or symbols
#   (Hangul fillers, blank Braille, the Mongolian vowel separator, two
#   Khmer vowels), variation selectors (Mongolian ones too) but the
#   two that pick text or emoji style, and the combining grapheme joiner;
# - a combining mark (those two selectors among them) that starts the
#   text, follows a slash, a backslash, a quote or an escape, or is the
#   fifth and later in a run, which would draw over its neighbours. Up
#   to four after a letter are kept: that is how macOS stores an accented
#   name, so "café" written either way reads the same, and pointed
#   Hebrew and Tibetan stacks need that many; an emoji keeps its style
#   selector, so "❤️" reads as typed.
# Everything else shows as it is: ZWJ and ZWNJ, emoji, and every space.
_ESCAPED_CATEGORIES = frozenset({"Cc", "Cf", "Zl", "Zp", "Cs", "Co", "Cn"})
_JOINERS = frozenset({0x200C, 0x200D})  # ZWNJ, ZWJ
_COMBINING = frozenset({"Mn", "Me"})
_COMBINING_RUN_MAX = 4
_BLANK_LOOKING = frozenset(
    [0x034F, 0x115F, 0x1160, 0x17B4, 0x17B5, 0x2800, 0x3164, 0xFFA0,
     *range(0x180B, 0x1810), *range(0xFE00, 0xFE0E), *range(0xE0100, 0xE01F0)])
_CUT = "…"

# One piece of a repr(): a whole backslash escape, or one character.
_REPR_PIECE = re.compile(
    r"\\(?:x[0-9a-fA-F]{2}|u[0-9a-fA-F]{4}|U[0-9a-fA-F]{8}|N\{[^}]*\}|.)|.", re.DOTALL)


def _is_escaped(ch: str) -> bool:
    return (
        (unicodedata.category(ch) in _ESCAPED_CATEGORIES and ord(ch) not in _JOINERS)
        or ord(ch) in _BLANK_LOOKING
    )


def _escape(ch: str) -> str:
    """`ch` as its Python escape; a printable one such as a Hangul filler
    has none from repr(), so it gets its code point."""
    shown = repr(ch)[1:-1]
    if shown != ch:
        return shown
    code = ord(ch)
    return f"\\u{code:04x}" if code <= 0xFFFF else f"\\U{code:08x}"


def _pieces(text: str) -> list[str]:
    """How each character of `text` shows, one piece per character: as
    itself, or as its Python escape (\\n, \\x1b, \\u202e), by the rules
    above."""
    pieces: list[str] = []
    run = 0  # combining marks in a row so far
    for i, ch in enumerate(text):
        combining = unicodedata.category(ch) in _COMBINING
        run = run + 1 if combining else 0
        if _is_escaped(ch) or (combining and (
                i == 0 or text[i - 1] in "/\\'" or pieces[-1] != text[i - 1]
                or run > _COMBINING_RUN_MAX)):
            pieces.append(_escape(ch))
        else:
            pieces.append(ch)
    return pieces


def _quoted_pieces(text: str) -> list[str]:
    """_pieces for text inside shown()'s quotes: a quote and a backslash
    escaped too, so a name can't close its own quotes early or pass
    itself off as an escape."""
    return ["\\'" if ch == "'" else "\\\\" if ch == "\\" else piece
            for ch, piece in zip(text, _pieces(text), strict=True)]


def _cut_end(pieces: list[str], limit: int) -> str:
    """The pieces joined, cut at the end to `limit` with an ellipsis,
    between whole pieces, so never inside an escape."""
    if sum(map(len, pieces)) <= limit:
        return "".join(pieces)
    kept = bisect.bisect_right(list(itertools.accumulate(map(len, pieces))), limit - 1)
    return "".join(pieces[:kept]) + _CUT


def _cut_middle(pieces: list[str], limit: int) -> str:
    """The pieces joined, cut in the middle to `limit` with an ellipsis,
    between whole pieces. The start and the end both show, so two long
    names that differ only at the end still read differently."""
    if sum(map(len, pieces)) <= limit:
        return "".join(pieces)
    budget = limit - len(_CUT)
    tail_budget = budget // 2
    head_end = bisect.bisect_right(
        list(itertools.accumulate(map(len, pieces))), budget - tail_budget)
    tail_start, used = len(pieces), 0
    while tail_start > head_end and used + len(pieces[tail_start - 1]) <= tail_budget:
        tail_start -= 1
        used += len(pieces[tail_start])
    # A kept combining mark whose letter was cut would draw over the "…".
    while tail_start < len(pieces) and unicodedata.category(pieces[tail_start][0]) in _COMBINING:
        tail_start += 1
    return "".join(pieces[:head_end]) + _CUT + "".join(pieces[tail_start:])


def shown(value: object, limit: int = 80) -> str:
    """A name or stored value as a log line or message quotes it.

    Text is quoted in single quotes, with the characters _pieces lists
    escaped, and a quote or backslash inside escaped as \\' and \\\\,
    and cut in the middle when longer than `limit` (quotes included):
    on one line, never cut inside an escape, the closing quote always
    kept. Any other value (a number, a list) is shown as its repr, split
    into whole escapes and cut the same way. The message goes to the log
    and to the user, and a corrupt field can hold anything, up to a
    whole running-config with its secrets in it.
    """
    if isinstance(value, str):
        return "'" + _cut_middle(_quoted_pieces(value), max(limit - 2, 1)) + "'"
    # The pattern keeps each of repr()'s escapes whole, so the cut never
    # splits one; any other character goes through _pieces, as a custom
    # __repr__ can return a raw line break or control character.
    pieces = [piece if piece.startswith("\\") else _pieces(piece)[0]
              for piece in _REPR_PIECE.findall(repr(value))]
    return _cut_middle(pieces, limit)


def brief(text: str, limit: int = 160) -> str:
    """An error's text as a failure message quotes it: its first line,
    with control characters escaped, cut short at the end.

    The checks here already cut the values they quote (see shown), but
    an error raised elsewhere, such as a database driver's, can quote
    stored text in full. Escaping keeps a carriage return or a terminal
    escape sequence in that text from splitting or restyling a log line.
    """
    return _cut_end(_pieces(text.partition("\n")[0]), limit)


def escaped(text: str, limit: int = 80) -> str:
    """`text` unquoted, escaped as shown() escapes it and cut in the
    middle: a name as it reads in a list, kept on one line.

    shown() quotes a name; this is for a list where quotes would read
    badly, such as "sw1, sw2 have cables plugged in".
    """
    return _cut_middle(_pieces(text), limit)


def path_text(path: object) -> str:
    """A file path as a log line or message names it: escaped and cut
    in the middle only past PATH_LIMIT, so a real path reads in full but
    a line break or terminal escape in a file's name can't split or
    restyle a line."""
    return escaped(str(path), PATH_LIMIT)


def os_reason(exc: OSError) -> str:
    """Why a file operation failed: the error's class and its strerror
    ("PermissionError: Permission denied"). The error's own text repeats
    the path, so it is quoted only when there is no strerror, and then
    short (see brief)."""
    return f"{type(exc).__name__}: {exc.strerror or brief(str(exc), REASON_LIMIT)}"


def reason(exc: BaseException) -> str:
    """Why rebuilding a stored plan failed, as its message quotes it.

    A CheckError's own message is quoted whole, up to brief()'s limit:
    it already quotes the value short, and the range or choices it names
    are the point. Any other error, such as the TypeError for an
    unexpected keyword naming a stored key, can quote stored content in
    full, so it gets its class and its text quoted, escaped as shown()
    escapes it (a quote and a backslash inside included), and cut at the
    end to REASON_LIMIT, between whole escapes.
    """
    if isinstance(exc, CheckError):
        return brief(str(exc))
    # Cut at the end, unlike a name: an error's text says what went
    # wrong first, and what it quotes after.
    quoted = _cut_end(_quoted_pieces(str(exc)), REASON_LIMIT - 2)
    return f"{type(exc).__name__}: '{quoted}'"


def _in_package(filename: str) -> bool:
    # "<string>" and the like (generated code) name no file at all.
    return (not filename.startswith("<")
            and Path(os.path.realpath(filename)).is_relative_to(_PACKAGE_DIR))


def failure_summary(exc: BaseException, why: str | None = None) -> str:
    """Why and where reading or storing a plan failed, on one line.

    The log gets this, and failure_frames, in place of the error's
    traceback, whose last line is the error's own text: it can quote
    stored content in full. `why` is the short reason (reason() by
    default; describe_failure for a database error). The place named is
    the innermost frame in NetPlanner's own code, so the call into a
    library or the standard library that failed, not a line inside it;
    the innermost frame overall if none is NetPlanner's.
    """
    frames = traceback.extract_tb(exc.__traceback__)
    frame = ([f for f in frames if _in_package(f.filename)] or frames)[-1]
    where = Path(os.path.realpath(frame.filename))
    shown_file = (where.relative_to(_SOURCE_ROOT).as_posix()
                  if where.is_relative_to(_SOURCE_ROOT) else where.name)
    return (f"{why or reason(exc)} "
            f"(at {shown_file}:{frame.lineno} in {frame.name})")


def failure_frames(exc: BaseException) -> str:
    """The error's traceback without its message lines.

    Each frame's file, line, function and line of code: code, never
    stored data, so a bug in the code that rebuilds a plan can still be
    traced from the log. An error raised while handling another, or
    from it, lists that one's frames first, under a separator line of
    its own and again without its text, as Python's traceback does.
    """
    chain: list[BaseException] = []
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        chain.append(current)
        current = (current.__cause__ if current.__cause__ is not None
                   else None if current.__suppress_context__ else current.__context__)
    blocks = [
        "Traceback (most recent call last; error text left out):\n"
        + "".join(traceback.format_list(traceback.extract_tb(error.__traceback__)))
        for error in reversed(chain)
    ]
    separator = f"\n{_CHAIN_SEPARATOR}\n"
    return separator.join(block.rstrip("\n") for block in blocks)


# Between the frames of chained errors in failure_frames.
_CHAIN_SEPARATOR = "-- the error above led to this one --"


def check_choice[E: Enum](what: str, data: dict, name: str, choices: type[E],
                          default: object = None) -> E:
    """The member of `choices` the field names, or `default` if absent.

    Enum's own error quotes the value in full; this one quotes it short,
    as the other checks do. With no default, a missing field is refused
    like an unknown one.
    """
    value = data.get(name, default)
    try:
        return choices(value)
    except ValueError:
        raise CheckError(
            f"{what} field {shown(name)} is not a known {choices.__name__}: {shown(value)}"
        ) from None


def check_keys(what: str, data: object, allowed: Collection[str],
               required: Collection[str] = ()) -> None:
    """`data` is a JSON object with every key in `required` and no key
    outside `allowed`. `what` is a noun phrase: "a model", "the hardware".

    For the equipment catalog's files: a misspelt key ("modul_slots")
    would otherwise be skipped, and what it held silently lost.
    """
    if not isinstance(data, dict):
        raise CheckError(f"{what} must be an object, not a {type(data).__name__}")
    unknown = [key for key in data if key not in allowed]
    if unknown:
        raise CheckError(f"unknown key {shown(unknown[0])} in {what}")
    missing = [key for key in required if key not in data]
    if missing:
        raise CheckError(f"no {shown(missing[0])} in {what}")


# How deeply a catalog or project file's arrays and objects may nest:
# the shipped catalog files go about ten deep, a plan seven. Checked
# before parsing, so the limit doesn't rest on where an interpreter's
# json module runs out of stack, or on whether it does at all (3.14's
# no longer fails on unclosed brackets).
MAX_JSON_DEPTH = 100
# A JSON string, escapes included, or a bracket outside one. A string
# left open runs to the end of the text: matched there once, rather than
# retried from every later quote (quadratic), and its brackets are not
# counted, so json.loads reports the open string.
_JSON_TOKEN = re.compile(r'"(?:[^"\\]+|\\.)*"?|[\[\]{}]', re.S)


class NestedTooDeep(CheckError):
    """JSON text whose arrays and objects nest past the limit."""


def check_depth(text: str, limit: int = MAX_JSON_DEPTH) -> None:
    """`text`'s arrays and objects nest at most `limit` deep."""
    depth = 0
    for match in _JSON_TOKEN.finditer(text):
        token = match.group()
        if token in ("[", "{"):
            depth += 1
            if depth > limit:
                raise NestedTooDeep(f"not valid JSON: nested more than {limit} deep")
        elif token in ("]", "}"):
            depth -= 1


def parse_json(raw: bytes) -> Any:
    """A catalog file's bytes as JSON, read as a .netplan file is: UTF-8,
    a byte order mark skipped, no repeated key or invalid Unicode text.
    It nests at most MAX_JSON_DEPTH deep.

    Anything wrong is a CheckError, so located() can name the file.
    """
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        error = CheckError(f"not UTF-8 text: byte 0x{raw[exc.start]:02x} at offset {exc.start}")
    else:
        check_depth(text)
        try:
            return json.loads(text, object_pairs_hook=strict_object)
        except CheckError:
            raise
        except json.JSONDecodeError as exc:
            error = CheckError(
                f"not valid JSON: {exc.msg} at line {exc.lineno} column {exc.colno}")
        except ValueError as exc:  # an integer of more than 4300 digits
            error = CheckError(f"not valid JSON: {shown(str(exc))}")
    raise error


@contextmanager
def located(where: str) -> Iterator[None]:
    """Name where a CheckError raised inside happened, outermost first:
    "cisco.json, model 'C9300-48P': a model has an unknown key 'speeed'".

    `where` should quote any stored value through shown().
    """
    try:
        yield
    except LocatedError as exc:
        raise LocatedError(f"{where}, {exc}") from None
    except CheckError as exc:
        raise LocatedError(f"{where}: {exc}") from None


def label(kind: str, data: object, key: str) -> str:
    """How located() names an object: "model 'C9300-48P'", or just
    "model" when it has no text under `key` to go by."""
    name = data.get(key) if isinstance(data, dict) else None
    return f"{kind} {shown(name)}" if isinstance(name, str) else kind


def check_member(what: str, data: dict, name: str, choices: Collection[str]) -> None:
    """The field, if present, is one of `choices`, which are text."""
    if name in data and not (isinstance(data[name], str) and data[name] in choices):
        raise CheckError(f"{what} field {shown(name)} is not one of {sorted(choices)}: "
                         f"{shown(data[name])}")


def check_text_list(what: str, data: dict, name: str) -> None:
    """The field, if present, is a list of text."""
    if name in data and not (
        isinstance(data[name], list) and all(isinstance(item, str) for item in data[name])
    ):
        raise CheckError(f"{what} field {shown(name)} is not a list of text: {shown(data[name])}")


def check_not_blank(what: str, data: dict, name: str) -> None:
    """The field, if present, is text with something other than blanks in it."""
    check_text(what, data, name)
    if name in data and is_blank(data[name]):
        raise CheckError(f"{what} field {shown(name)} is blank: {shown(data[name])}")


def check_date(what: str, data: dict, name: str) -> None:
    """The field, if present, is a date written as YYYY-MM-DD."""
    if name in data and not (isinstance(data[name], str) and _DATE.fullmatch(data[name])):
        raise CheckError(f"{what} field {shown(name)} is not a YYYY-MM-DD date: "
                         f"{shown(data[name])}")


def require_object(what: str, data: object) -> dict:
    """A copy of `data`, which must be a JSON object."""
    if not isinstance(data, dict):
        raise CheckError(f"a {what} is a {type(data).__name__}, not an object")
    return dict(data)


def check_text(what: str, data: dict, *names: str, optional: tuple[str, ...] = ()) -> None:
    """Each named field, if present, is text; those in `optional` may be null."""
    for name in (*names, *optional):
        if name not in data or (name in optional and data[name] is None):
            continue
        if not isinstance(data[name], str):
            raise CheckError(f"{what} field {shown(name)} is not text: {shown(data[name])}")
        check_unicode(f"{what} field {shown(name)}", data[name])


def check_bool(what: str, data: dict, *names: str) -> None:
    """Each named field, if present, is true or false."""
    for name in names:
        if name in data and not isinstance(data[name], bool):
            raise CheckError(
                f"{what} field {shown(name)} is not true or false: {shown(data[name])}")


def check_number(
    what: str,
    data: dict,
    name: str,
    low: float,
    high: float,
    *,
    integer: bool = False,
    optional: bool = False,
) -> None:
    """The field, if present, is a number from `low` to `high`.

    With `optional` it may also be null. bool is an int to Python, but
    true is not a quantity or a coordinate, so it's refused. With
    `integer`, a whole number written as a float (10.0, which JSON
    Schema counts as an integer and other tools write) is accepted and
    stored as an int.
    """
    if name not in data or (optional and data[name] is None):
        return
    data[name] = _number(what, name, data[name], low, high, integer)


def _number(what: str, name: str, value: object, low: float, high: float,
            integer: bool, key: str | None = None) -> int | float:
    """`value` checked as check_number describes, a whole float made an int.

    The error quotes the value as stored (4095.0), not as converted.
    """
    number = value
    if integer and isinstance(value, float) and value.is_integer():
        number = int(value)  # NaN and infinity aren't whole, so never get here
    kinds = (int,) if integer else (int, float)
    if isinstance(number, bool) or not isinstance(number, kinds) or not low <= number <= high:
        kind = "a whole number" if integer else "a number"
        raise CheckError(
            f"{what} field {shown(name)}{'' if key is None else f' at {shown(key)}'} "
            f"is not {kind} from {low} to {high}: {shown(value)}"
        )
    return number


def check_position(what: str, data: dict, *names: str) -> None:
    """Coordinates: any number within the canvas's reach."""
    for name in names:
        check_number(what, data, name, -MAX_COORD, MAX_COORD)


def check_color(what: str, data: dict, name: str = "color") -> None:
    """A #rrggbb color, the only form the canvas and every exporter read."""
    if name in data and not (
        isinstance(data[name], str) and _HEX_COLOR.fullmatch(data[name])
    ):
        raise CheckError(f"{what} field {shown(name)} is not a #rrggbb color: {shown(data[name])}")


def check_number_list(
    what: str, data: dict, name: str, low: float, high: float, *, integer: bool = False
) -> None:
    """The field, if present, is a list of numbers from `low` to `high`."""
    if name not in data:
        return
    values = data[name]
    if not isinstance(values, list):
        raise CheckError(f"{what} field {shown(name)} is not a list: {shown(values)}")
    data[name] = [_number(what, name, value, low, high, integer) for value in values]


def check_number_map(what: str, data: dict, name: str, low: float, high: float, *,
                     integer: bool = False) -> None:
    """The field, if present, maps text keys to numbers from `low` to `high`.

    With `integer`, whole numbers written as floats are stored as ints,
    as check_number does.
    """
    if name not in data:
        return
    mapping = data[name]
    if not isinstance(mapping, dict) or not all(isinstance(k, str) for k in mapping):
        raise CheckError(
            f"{what} field {shown(name)} is not a map of names to numbers: {shown(mapping)}"
        )
    for key, value in mapping.items():
        mapping[key] = _number(what, name, value, low, high, integer, key)


def require_list(what: str, data: dict, name: str) -> list:
    """The field, a JSON array, or [] if absent.

    Iterating anything else would read a string as its characters and an
    object as its keys, so an empty {} where a list belongs would load.
    """
    items = data.get(name, [])
    if not isinstance(items, list):
        raise CheckError(f"{what} field {shown(name)} is not a list: {shown(items)}")
    return items


# The plan's catalog and annotation lists: the key each is stored under
# and the name an error message gives it. A plan keeps each in a dict by
# id, so two entries with one id would silently become one when the plan
# is built.
STORED_KINDS = (
    ("sites", "sites"),
    ("vlans", "VLANs"),
    ("subnets", "subnets"),
    ("textboxes", "text boxes"),
    ("underlays", "underlays"),
)


def add_checked_link(plan: NetworkPlan, link: Link) -> None:
    """Add `link` to `plan`, refusing one whose end names a device the
    plan doesn't hold, and saying which link and which device (#202).

    The plan's own refusal names neither, so a file with one stray link
    among hundreds gave the reader nothing to look for.
    """
    # dict.fromkeys: a link from a missing device to itself names it once.
    ends = dict.fromkeys((link.a_device_id, link.b_device_id))
    missing = [d for d in ends if plan.get_device(d) is None]
    if len(missing) == 1:
        raise CheckError(
            f"link {shown(link.id)} connects device {shown(missing[0])}, "
            "which isn't in the plan"
        )
    if missing:
        raise CheckError(
            f"link {shown(link.id)} connects devices {shown(missing[0])} and "
            f"{shown(missing[1])}, neither of which is in the plan"
        )
    plan.add_link(link)


def check_unique_ids(what: str, items: list) -> None:
    """No two entries in `items` share an id.

    An entry without an id is given a fresh one when it is rebuilt, so
    only given ids count. An entry that isn't an object, or whose id isn't
    text, is left for the rebuild to refuse with the reason that applies.
    """
    ids = [item["id"] for item in items
           if isinstance(item, dict) and isinstance(item.get("id"), str)]
    if len(ids) != len(set(ids)):
        raise CheckError(f"two {what} share an id")

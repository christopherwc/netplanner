"""Field checks for plan objects read back from storage.

A plan comes back from JSON, in a .netplan file or the database, as
plain dicts. Building an entity with Entity(**data) checks nothing, so a
hand-edited or corrupt file with "x": "10" or "color": "red" loaded
cleanly and then crashed whatever first did arithmetic with the field:
the canvas, a card, the Hardware tab, the PNG exporter.

These checks run as each object is rebuilt. Each raises ValueError
naming the object and the field, and both loaders already report a
ValueError as a malformed plan rather than letting it escape. Numbers
are checked with plain comparisons, never a float conversion, so NaN,
infinity and a 400-digit integer are simply out of range rather than an
OverflowError.
"""
from __future__ import annotations

import re
from enum import Enum

# Far past anything drawn on a canvas, and small enough that sums of
# coordinates and sizes stay ordinary floats.
MAX_COORD = 10_000_000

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
        raise ValueError(f"{what} is not valid Unicode text: {shown(text)}")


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
            raise ValueError(f"a JSON object repeats the key {shown(key)}")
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


def shown(value: object, limit: int = 80) -> str:
    """A rejected value as an error message quotes it: its repr, cut short.

    The message goes to the log and to the user, and a corrupt field can
    hold anything, up to a whole running-config with its secrets in it.
    """
    text = repr(value)
    return text if len(text) <= limit else text[: limit - 1] + "…"


def brief(text: str, limit: int = 160) -> str:
    """An error's text as a load failure quotes it: its first line, cut short.

    The checks here already cut the values they quote (see shown), but
    an error raised elsewhere while a plan is rebuilt, such as an
    unexpected keyword naming a stored field, quotes stored text in full.
    """
    line = text.partition("\n")[0]
    return line if len(line) <= limit else line[: limit - 1] + "…"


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
        raise ValueError(
            f"{what} field {name!r} is not a known {choices.__name__}: {shown(value)}"
        ) from None


def require_object(what: str, data: object) -> dict:
    """A copy of `data`, which must be a JSON object."""
    if not isinstance(data, dict):
        raise ValueError(f"a {what} is a {type(data).__name__}, not an object")
    return dict(data)


def check_text(what: str, data: dict, *names: str, optional: tuple[str, ...] = ()) -> None:
    """Each named field, if present, is text; those in `optional` may be null."""
    for name in (*names, *optional):
        if name not in data or (name in optional and data[name] is None):
            continue
        if not isinstance(data[name], str):
            raise ValueError(f"{what} field {name!r} is not text: {shown(data[name])}")
        check_unicode(f"{what} field {name!r}", data[name])


def check_bool(what: str, data: dict, *names: str) -> None:
    """Each named field, if present, is true or false."""
    for name in names:
        if name in data and not isinstance(data[name], bool):
            raise ValueError(f"{what} field {name!r} is not true or false: {shown(data[name])}")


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
            integer: bool) -> int | float:
    """`value` checked as check_number describes, a whole float made an int."""
    if integer and isinstance(value, float) and value.is_integer():
        value = int(value)  # NaN and infinity aren't whole, so never get here
    kinds = (int,) if integer else (int, float)
    if isinstance(value, bool) or not isinstance(value, kinds) or not low <= value <= high:
        kind = "a whole number" if integer else "a number"
        raise ValueError(
            f"{what} field {name!r} is not {kind} from {low} to {high}: {shown(value)}"
        )
    return value


def check_position(what: str, data: dict, *names: str) -> None:
    """Coordinates: any number within the canvas's reach."""
    for name in names:
        check_number(what, data, name, -MAX_COORD, MAX_COORD)


def check_color(what: str, data: dict, name: str = "color") -> None:
    """A #rrggbb color, the only form the canvas and every exporter read."""
    if name in data and not (
        isinstance(data[name], str) and _HEX_COLOR.fullmatch(data[name])
    ):
        raise ValueError(f"{what} field {name!r} is not a #rrggbb color: {shown(data[name])}")


def check_number_list(
    what: str, data: dict, name: str, low: float, high: float, *, integer: bool = False
) -> None:
    """The field, if present, is a list of numbers from `low` to `high`."""
    if name not in data:
        return
    values = data[name]
    if not isinstance(values, list):
        raise ValueError(f"{what} field {name!r} is not a list: {shown(values)}")
    data[name] = [_number(what, name, value, low, high, integer) for value in values]


def check_number_map(what: str, data: dict, name: str, low: float, high: float) -> None:
    """The field, if present, maps text keys to numbers from `low` to `high`."""
    if name not in data:
        return
    mapping = data[name]
    if not isinstance(mapping, dict) or not all(isinstance(k, str) for k in mapping):
        raise ValueError(
            f"{what} field {name!r} is not a map of names to numbers: {shown(mapping)}"
        )
    for value in mapping.values():
        _number(what, name, value, low, high, False)


def require_list(what: str, data: dict, name: str) -> list:
    """The field, a JSON array, or [] if absent.

    Iterating anything else would read a string as its characters and an
    object as its keys, so an empty {} where a list belongs would load.
    """
    items = data.get(name, [])
    if not isinstance(items, list):
        raise ValueError(f"{what} field {name!r} is not a list: {shown(items)}")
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


def check_unique_ids(what: str, items: list) -> None:
    """No two entries in `items` share an id.

    An entry without an id is given a fresh one when it is rebuilt, so
    only given ids count. An entry that isn't an object, or whose id isn't
    text, is left for the rebuild to refuse with the reason that applies.
    """
    ids = [item["id"] for item in items
           if isinstance(item, dict) and isinstance(item.get("id"), str)]
    if len(ids) != len(set(ids)):
        raise ValueError(f"two {what} share an id")

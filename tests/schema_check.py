"""A small JSON Schema validator for the published schemas.

The schemas in netplanner/schemas/ (.netplan and the catalog files)
are checked against the code without adding a dependency, so this
supports only the draft 2020-12 keywords those schemas use. Any other
keyword raises SchemaError rather than being skipped: a schema that
used `minLength` or `oneOf` would otherwise pass every test here while
checking nothing.

check_schema() walks the whole schema first, so a keyword or a `$ref`
in a branch no instance reaches is refused too. validate() returns a
list of errors, each starting with the JSON path of the value it is
about (`$.devices[0].interfaces[2].access_vlan`), and an empty list for
a valid document.

Semantics follow the specification where Python differs from it:
- `integer` and `number` refuse true and false, which are ints to
  Python but not numbers to JSON. `integer` accepts a float with no
  fractional part (10.0), as the specification says; so does the loader.
- `const` and `enum` compare with JSON equality at any depth: true and
  1 differ, 1 and 1.0 don't.
- A range check is `minimum <= value <= maximum`, so NaN is out of
  every range rather than slipping past a pair of `<` comparisons.
- `pattern` is an ECMA-262 regex, unanchored. Only a small subset is
  translated (see _translate); any other construct, where Python's
  meaning could differ from ECMA's, raises SchemaError.
- A keyword that applies to one type (`pattern`, `minimum`,
  `properties`, `items`...) ignores values of other types.
- A `$ref` cycle that never moves into the instance (a definition that
  refers to itself, directly or through anyOf) raises SchemaError
  rather than recursing until Python gives up.
"""

from __future__ import annotations

import re
from functools import lru_cache
from typing import Any

# Keywords that only describe: accepted anywhere, checked by nothing.
ANNOTATIONS = frozenset({"$schema", "$id", "title", "description"})
# Keywords that constrain an instance, each handled in _check below.
ASSERTIONS = frozenset({
    "$ref", "type", "const", "enum", "anyOf", "properties", "required",
    "additionalProperties", "items", "minimum", "maximum", "pattern",
    "minLength", "maxLength",
})
SUPPORTED = ANNOTATIONS | ASSERTIONS | {"$defs"}

_TYPES = ("object", "array", "string", "integer", "number", "boolean", "null")
_REF_PREFIX = "#/$defs/"


class SchemaError(Exception):
    """The schema itself uses something this validator can't check."""


def _is_type(value: Any, name: str) -> bool:
    if name == "object":
        return isinstance(value, dict)
    if name == "array":
        return isinstance(value, list)
    if name == "string":
        return isinstance(value, str)
    if name == "boolean":
        return isinstance(value, bool)
    if name == "null":
        return value is None
    if isinstance(value, bool):
        return False
    if name == "integer":
        return isinstance(value, int) or (isinstance(value, float) and value.is_integer())
    return isinstance(value, (int, float))  # number


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


# Characters that may follow a backslash as themselves: the regex syntax
# characters, which every engine reads the same way when escaped. These
# are the only identity escapes ECMA-262 allows with its u flag; `-` is
# allowed too, but only in a class.
_IDENTITY_ESCAPES = frozenset("^$\\.*+?()[]{}|/")
_HEX4 = re.compile(r"[0-9a-fA-F]{4}")
_BRACES = re.compile(r"\{(\d+)(?:,(\d*))?\}")


@lru_cache
def _compile(pattern: str) -> re.Pattern[str]:
    translated = _translate(pattern)
    try:
        return re.compile(translated)
    except re.error as exc:  # a class range out of order, say
        raise SchemaError(f"pattern {pattern!r}: {exc}") from None


def _translate(pattern: str) -> str:
    """`pattern`, an ECMA-262 regex, as a Python regex with the same meaning.

    Supported: `^` first, `$` last, literal characters up to U+FFFF,
    `\\uXXXX` (not a surrogate), an escaped syntax character (and `\\-`
    in a class), character classes (negated or not, with ranges) and the
    quantifiers `*`, `+`, `?` and `{n}`, `{n,}`, `{n,m}` with n <= m.
    Everything else raises SchemaError: `.`, `\\d`, `\\w`, `\\s` and `\\b`
    match different characters in different engines, other identity
    escapes are errors under ECMA-262's u flag, and groups, alternation
    and lookarounds aren't needed.
    """
    beyond = [char for char in pattern if ord(char) > 0xFFFF]
    if beyond:
        # Without the u flag ECMA-262 reads one as two UTF-16 units.
        raise SchemaError(f"pattern {pattern!r}: {beyond[0]!r} is above U+FFFF")
    out: list[str] = []
    i, atom = 0, False
    while i < len(pattern):
        char = pattern[i]
        if char == "^" and i == 0:
            out.append("^")
            i, atom = i + 1, False
        elif char == "$" and i == len(pattern) - 1:
            out.append(r"\Z")  # Python's $ also matches before a final newline
            i, atom = i + 1, False
        elif char == "\\":
            text, i = _escape(pattern, i, in_class=False)
            out.append(text)
            atom = True
        elif char == "[":
            text, i = _class(pattern, i)
            out.append(text)
            atom = True
        elif char in "*+?{":
            braces = _BRACES.match(pattern, i)
            if not atom or (char == "{" and not braces):
                raise SchemaError(f"pattern {pattern!r}: unsupported quantifier at {i}")
            if braces and braces.group(2) and int(braces.group(1)) > int(braces.group(2)):
                raise SchemaError(f"pattern {pattern!r}: a quantifier at {i} with min > max")
            end = braces.end() if char == "{" and braces else i + 1
            out.append(pattern[i:end])
            i, atom = end, False
        elif char in "^$.()|]}":
            raise SchemaError(f"pattern {pattern!r}: {char!r} at {i} is not supported")
        else:
            out.append(re.escape(char))
            i, atom = i + 1, True
    return "".join(out)


def _escape(pattern: str, i: int, *, in_class: bool) -> tuple[str, int]:
    """The escape at pattern[i] (a backslash) as Python reads it, and the
    index after it."""
    following = pattern[i + 1:i + 2]
    if following == "u" and _HEX4.fullmatch(pattern, i + 2, i + 6):
        if 0xD800 <= int(pattern[i + 2:i + 6], 16) <= 0xDFFF:
            raise SchemaError(f"pattern {pattern!r}: a surrogate escape at {i}")
        return pattern[i:i + 6], i + 6
    if following and (following in _IDENTITY_ESCAPES or (in_class and following == "-")):
        return pattern[i:i + 2], i + 2
    raise SchemaError(f"pattern {pattern!r}: escape \\{following} at {i} is not supported")


def _class(pattern: str, i: int) -> tuple[str, int]:
    """The character class starting at pattern[i], and the index after it."""
    out, i = ["["], i + 1
    if pattern[i:i + 1] == "^":
        out.append("^")
        i += 1
    opened = len(out)
    while i < len(pattern) and pattern[i] != "]":
        if pattern[i] == "\\":
            text, i = _escape(pattern, i, in_class=True)
            out.append(text)
        elif pattern[i] == "[" or pattern[i:i + 2] in ("&&", "~~", "||", "--"):
            # Python reserves these for set operations and warns.
            raise SchemaError(f"pattern {pattern!r}: {pattern[i]!r} in a class at {i}")
        else:
            out.append(pattern[i])
            i += 1
    if i >= len(pattern) or len(out) == opened:  # ECMA's [] matches nothing
        raise SchemaError(f"pattern {pattern!r}: an empty or unclosed class")
    return "".join(out) + "]", i + 1


def _same(a: Any, b: Any) -> bool:
    """JSON equality, at any depth: 1 and true differ, 1 and 1.0 don't."""
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    if _is_number(a) and _is_number(b):
        return bool(a == b)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(_same(x, y) for x, y in zip(a, b, strict=True))
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_same(a[key], b[key]) for key in a)
    if isinstance(a, str) and isinstance(b, str):
        return a == b
    return a is None and b is None


def check_schema(schema: Any, root: dict | None = None, path: str = "#") -> None:
    """Raise SchemaError if any part of `schema` can't be checked here."""
    if root is None:
        if not isinstance(schema, dict):
            raise SchemaError(f"{path}: a schema must be an object")
        check_schema(schema, schema, path)
        _check_ref_cycles(schema)
        return
    if not isinstance(schema, (dict, bool)):
        raise SchemaError(f"{path}: a schema must be an object or a boolean")
    if isinstance(schema, bool):
        return
    unknown = sorted(set(schema) - SUPPORTED)
    if unknown:
        raise SchemaError(f"{path}: unsupported keyword(s) {', '.join(unknown)}")
    if "$ref" in schema:
        resolve(root, schema["$ref"])
    if "type" in schema:
        names = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
        for name in names:
            if name not in _TYPES:
                raise SchemaError(f"{path}: unknown type {name!r}")
    if "enum" in schema and not isinstance(schema["enum"], list):
        raise SchemaError(f"{path}: enum must be a list")
    if "required" in schema and not (
        isinstance(schema["required"], list)
        and all(isinstance(name, str) for name in schema["required"])
    ):
        raise SchemaError(f"{path}: required must be a list of names")
    for key in ("minLength", "maxLength"):
        if key in schema and not (
            type(schema[key]) is int and schema[key] >= 0  # bool is no length
        ):
            raise SchemaError(f"{path}: {key} must be a whole number of at least 0")
    for key in ("minimum", "maximum"):
        if key in schema and not _is_number(schema[key]):
            raise SchemaError(f"{path}: {key} must be a number")
    if "pattern" in schema:
        if not isinstance(schema["pattern"], str):
            raise SchemaError(f"{path}: pattern must be a string")
        _compile(schema["pattern"])
    for key in ("$defs", "properties"):
        if key in schema:
            if not isinstance(schema[key], dict):
                raise SchemaError(f"{path}: {key} must be an object")
            for name, sub in schema[key].items():
                check_schema(sub, root, f"{path}/{key}/{name}")
    for key in ("items", "additionalProperties"):
        if key in schema:
            check_schema(schema[key], root, f"{path}/{key}")
    if "anyOf" in schema:
        if not isinstance(schema["anyOf"], list) or not schema["anyOf"]:
            raise SchemaError(f"{path}: anyOf must be a non-empty list")
        for index, sub in enumerate(schema["anyOf"]):
            check_schema(sub, root, f"{path}/anyOf/{index}")


def _in_place(schema: Any) -> list[str]:
    """The $refs `schema` applies to the same value it is applied to:
    its own and those of its anyOf branches, at any depth."""
    if not isinstance(schema, dict):
        return []
    refs = [schema["$ref"]] if "$ref" in schema else []
    for sub in schema.get("anyOf", []):
        refs += _in_place(sub)
    return refs


def _check_ref_cycles(root: dict) -> None:
    """Refuse a chain of $refs that comes back to where it started
    without stepping into a property or an item: it never terminates."""
    def visit(schema: Any, trail: tuple[str, ...]) -> None:
        for ref in _in_place(schema):
            if ref in trail:
                raise SchemaError(f"$ref cycle: {' -> '.join((*trail, ref))}")
            visit(resolve(root, ref), (*trail, ref))

    visit(root, ())
    for name in root.get("$defs", {}):
        ref = _REF_PREFIX + name
        visit(resolve(root, ref), (ref,))


def resolve(root: dict, ref: Any) -> Any:
    """The schema `ref` names; only references into the root's $defs."""
    if not isinstance(ref, str) or not ref.startswith(_REF_PREFIX):
        raise SchemaError(f"unsupported $ref {ref!r}: only {_REF_PREFIX}<name> is")
    name = ref[len(_REF_PREFIX):]
    defs = root.get("$defs", {})
    if name not in defs:
        raise SchemaError(f"$ref {ref!r} names no definition")
    return defs[name]


def validate(instance: Any, schema: dict) -> list[str]:
    """Errors found validating `instance` against `schema`, or []."""
    check_schema(schema)
    errors: list[str] = []
    _check(instance, schema, schema, "$", errors)
    return errors


def _check(value: Any, schema: Any, root: dict, path: str, errors: list[str]) -> None:
    if schema is True:
        return
    if schema is False:
        errors.append(f"{path}: no value is allowed here")
        return
    if "$ref" in schema:
        _check(value, resolve(root, schema["$ref"]), root, path, errors)
    if "type" in schema:
        names = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
        if not any(_is_type(value, name) for name in names):
            errors.append(f"{path}: {_shown(value)} is not of type {' or '.join(names)}")
            return
    if "const" in schema and not _same(value, schema["const"]):
        errors.append(f"{path}: {_shown(value)} is not {schema['const']!r}")
    if "enum" in schema and not any(_same(value, option) for option in schema["enum"]):
        errors.append(f"{path}: {_shown(value)} is not one of {schema['enum']}")
    if "anyOf" in schema:
        branches = []
        for sub in schema["anyOf"]:
            found: list[str] = []
            _check(value, sub, root, path, found)
            if not found:
                break
            branches.append(found)
        else:
            errors.append(f"{path}: {_shown(value)} matches none of anyOf")
            errors.extend(error for found in branches for error in found)
    if _is_number(value):
        if "minimum" in schema and not value >= schema["minimum"]:
            errors.append(f"{path}: {_shown(value)} is below the minimum {schema['minimum']}")
        if "maximum" in schema and not value <= schema["maximum"]:
            errors.append(f"{path}: {_shown(value)} is above the maximum {schema['maximum']}")
    if isinstance(value, str):
        # Counted in code points, as the specification says, which is
        # what Python's len counts.
        if "minLength" in schema and len(value) < schema["minLength"]:
            errors.append(f"{path}: {_shown(value)} is shorter than {schema['minLength']}")
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            errors.append(f"{path}: {_shown(value)} is longer than {schema['maxLength']}")
    if isinstance(value, str) and "pattern" in schema \
            and not _compile(schema["pattern"]).search(value):
        errors.append(f"{path}: {_shown(value)} does not match {schema['pattern']!r}")
    if isinstance(value, list) and "items" in schema:
        for index, item in enumerate(value):
            _check(item, schema["items"], root, f"{path}[{index}]", errors)
    if isinstance(value, dict):
        _check_object(value, schema, root, path, errors)


def _check_object(value: dict, schema: dict, root: dict, path: str,
                  errors: list[str]) -> None:
    for name in schema.get("required", []):
        if name not in value:
            errors.append(f"{path}: required property {name!r} is missing")
    properties = schema.get("properties", {})
    extra = schema.get("additionalProperties", True)
    for name, item in value.items():
        where = f"{path}.{name}"
        if name in properties:
            _check(item, properties[name], root, where, errors)
        elif extra is False:
            errors.append(f"{path}: property {name!r} is not allowed")
        else:
            _check(item, extra, root, where, errors)


def _shown(value: Any, limit: int = 60) -> str:
    text = repr(value)
    return text if len(text) <= limit else text[: limit - 1] + "…"

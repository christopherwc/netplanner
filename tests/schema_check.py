"""A small JSON Schema validator for the published .netplan schema.

The schema in netplanner/schemas/ is checked against what the app
writes without adding a dependency, so this supports only the draft
2020-12 keywords that schema uses. Any other keyword raises
SchemaError rather than being skipped: a schema that used `minLength`
or `oneOf` would otherwise pass every test here while checking nothing.

check_schema() walks the whole schema first, so a keyword or a `$ref`
in a branch no instance reaches is refused too. validate() returns a
list of errors, each starting with the JSON path of the value it is
about (`$.devices[0].interfaces[2].access_vlan`), and an empty list for
a valid document.

Semantics follow the specification where Python differs from it:
- `integer` and `number` refuse true and false, which are ints to
  Python but not numbers to JSON. `integer` also refuses 1.0, as the
  loader does.
- A range check is `minimum <= value <= maximum`, so NaN is out of
  every range rather than slipping past a pair of `<` comparisons.
- `pattern` is unanchored, as in ECMA-262. A trailing `$` means the end
  of the string; Python's `$` would also match before a final newline.
- A keyword that applies to one type (`pattern`, `minimum`,
  `properties`, `items`...) ignores values of other types.
"""

from __future__ import annotations

import re
from typing import Any

# Keywords that only describe: accepted anywhere, checked by nothing.
ANNOTATIONS = frozenset({"$schema", "$id", "title", "description"})
# Keywords that constrain an instance, each handled in _check below.
ASSERTIONS = frozenset({
    "$ref", "type", "const", "enum", "anyOf", "properties", "required",
    "additionalProperties", "items", "minimum", "maximum", "pattern",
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
        return isinstance(value, int)
    return isinstance(value, (int, float))  # number


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _compile(pattern: str) -> re.Pattern[str]:
    if pattern.endswith("$") and not pattern.endswith("\\$"):
        pattern = pattern[:-1] + r"\Z"
    return re.compile(pattern)


def _same(a: Any, b: Any) -> bool:
    """JSON equality: 1 and true differ, 1 and 1.0 don't."""
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    return bool(a == b)


def check_schema(schema: Any, root: dict | None = None, path: str = "#") -> None:
    """Raise SchemaError if any part of `schema` can't be checked here."""
    if root is None:
        if not isinstance(schema, dict):
            raise SchemaError(f"{path}: a schema must be an object")
        root = schema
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

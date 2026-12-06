"""The layers depend downward, and the shared checks on nothing (#288).

The README's architecture keeps the domain free of persistence, export,
the application layer and the GUI. The field checks both the catalog
loader and the plan loaders use live in netplanner/checks.py, beside
the layers, which works only while that module imports nothing from
netplanner at run time: one such import could close a circular import.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

PACKAGE = Path(__file__).resolve().parent.parent / "netplanner"
ABOVE_THE_DOMAIN = ("netplanner.persistence", "netplanner.export", "netplanner.app",
                    "netplanner.gui")


def _package_of(path: Path) -> list[str]:
    """The dotted package `path` sits in, as parts: ["netplanner", "domain"]."""
    return ["netplanner", *path.resolve().parent.relative_to(PACKAGE).parts]


def _runtime_imports(path: Path, package: list[str] | None = None) -> list[str]:
    """Every module `path` imports when it runs, as absolute dotted names.

    A relative import is resolved against the file's package, so
    `from ..persistence import db` in netplanner/domain counts as
    netplanner.persistence. `from X import Y` is recorded as both X and
    X.Y, since Y may be a submodule (`from netplanner import gui`). An
    import under `if TYPE_CHECKING:` (or `typing.TYPE_CHECKING`) is for
    annotations only and never executes, so it is left out. Imports by
    importlib, at run time, are not seen: none of these modules use it.
    """
    package = _package_of(path) if package is None else package
    tree = ast.parse(path.read_text(encoding="utf-8"))
    skipped = {
        id(node)
        for block in ast.walk(tree)
        if isinstance(block, ast.If)
        and ast.unparse(block.test) in ("TYPE_CHECKING", "typing.TYPE_CHECKING")
        for stmt in block.body
        for node in ast.walk(stmt)
    }
    names = []
    for node in ast.walk(tree):
        if id(node) in skipped:
            continue
        if isinstance(node, ast.Import):
            names += [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            base = package[: len(package) - node.level + 1] if node.level else []
            module = ".".join([*base, *([node.module] if node.module else [])])
            names.append(module)
            names += [f"{module}.{alias.name}" for alias in node.names]
    return names


def test_the_shared_checks_import_nothing_from_netplanner():
    imports = _runtime_imports(PACKAGE / "checks.py")
    assert imports  # the scan found the module's imports
    assert [m for m in imports if m.split(".")[0] == "netplanner"] == []


def test_type_checking_imports_are_not_counted(tmp_path):
    module = tmp_path / "sample.py"
    module.write_text(
        "import json\n"
        "import typing\n"
        "from typing import TYPE_CHECKING\n"
        "if TYPE_CHECKING:\n"
        "    from netplanner.domain.model import NetworkPlan\n"
        "if typing.TYPE_CHECKING:\n"
        "    import netplanner.gui\n",
        encoding="utf-8",
    )
    assert _runtime_imports(module, ["netplanner", "domain"]) == [
        "json", "typing", "typing", "typing.TYPE_CHECKING",
    ]


def test_relative_and_submodule_imports_are_resolved(tmp_path):
    """The forms a plain module-name scan would miss."""
    module = tmp_path / "sample.py"
    module.write_text(
        "from ..persistence import db\n"
        "from .entities import Link\n"
        "from . import model\n"
        "from netplanner import gui\n",
        encoding="utf-8",
    )
    imports = _runtime_imports(module, ["netplanner", "domain"])
    assert "netplanner.persistence" in imports
    assert "netplanner.domain.entities" in imports
    assert "netplanner.domain.model" in imports
    assert "netplanner.gui" in imports
    assert [m for m in imports if m.startswith(ABOVE_THE_DOMAIN)] == [
        "netplanner.persistence", "netplanner.persistence.db", "netplanner.gui",
    ]


@pytest.mark.parametrize("path", sorted((PACKAGE / "domain").rglob("*.py")),
                         ids=lambda p: str(p.relative_to(PACKAGE)))
def test_the_domain_imports_nothing_above_it(path):
    above = [m for m in _runtime_imports(path) if m.startswith(ABOVE_THE_DOMAIN)]
    assert above == []


def test_the_old_address_is_the_same_module():
    """Not a copy of the names: private ones and patches carry over."""
    import netplanner.persistence.checks as old
    from netplanner import checks
    from netplanner.persistence.checks import _PACKAGE_DIR

    assert old is checks
    assert _PACKAGE_DIR is checks._PACKAGE_DIR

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


def _runtime_imports(path: Path) -> list[str]:
    """Every module `path` imports when it runs.

    An import under `if TYPE_CHECKING:` is for annotations only and never
    executes, so it is left out.
    """
    tree = ast.parse(path.read_text(encoding="utf-8"))
    skipped = {
        id(node)
        for block in ast.walk(tree)
        if isinstance(block, ast.If) and ast.unparse(block.test) == "TYPE_CHECKING"
        for stmt in block.body
        for node in ast.walk(stmt)
    }
    names = []
    for node in ast.walk(tree):
        if id(node) in skipped:
            continue
        if isinstance(node, ast.Import):
            names += [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.append(node.module)
    return names


def test_the_shared_checks_import_nothing_from_netplanner():
    imports = _runtime_imports(PACKAGE / "checks.py")
    assert imports  # the scan found the module's imports
    assert [m for m in imports if m.split(".")[0] == "netplanner"] == []


def test_type_checking_imports_are_not_counted(tmp_path):
    module = tmp_path / "sample.py"
    module.write_text(
        "import json\n"
        "from typing import TYPE_CHECKING\n"
        "if TYPE_CHECKING:\n"
        "    from netplanner.domain.model import NetworkPlan\n",
        encoding="utf-8",
    )
    assert _runtime_imports(module) == ["json", "typing"]


@pytest.mark.parametrize("path", sorted((PACKAGE / "domain").rglob("*.py")),
                         ids=lambda p: str(p.relative_to(PACKAGE)))
def test_the_domain_imports_nothing_above_it(path):
    above = [m for m in _runtime_imports(path) if m.startswith(ABOVE_THE_DOMAIN)]
    assert above == []


def test_the_old_address_gives_the_same_checks():
    """Code written before the move still gets the very same objects."""
    from netplanner import checks
    from netplanner.persistence import checks as old

    assert old.CheckError is checks.CheckError
    assert old.check_number is checks.check_number
    assert old.MAX_SPEED_MBPS == checks.MAX_SPEED_MBPS

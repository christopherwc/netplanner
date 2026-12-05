"""#237: a .netplan file from a newer format version is refused before
any field is read, naming both versions, rather than failing on the
first key this build doesn't know or opening half-read."""

from __future__ import annotations

import json
import logging

import pytest

from netplanner.errors import ProjectFileError
from netplanner.persistence.project_file import FORMAT_VERSION, load_project


def _write(tmp_path, **envelope) -> object:
    doc = {"format": "netplan", "name": "Lab", "devices": [], "links": [], **envelope}
    path = tmp_path / "plan.netplan"
    path.write_text(json.dumps(doc), encoding="utf-8")
    return path


@pytest.mark.parametrize("version", [2, 2.0, 17])
def test_a_newer_version_is_refused_naming_both_versions(tmp_path, caplog, version):
    path = _write(tmp_path, version=version)
    with caplog.at_level(logging.WARNING, logger="netplanner.persistence.project_file"), \
            pytest.raises(ProjectFileError) as raised:
        load_project(path)
    message = str(raised.value)
    assert "was written by a newer version of NetPlanner" in message
    assert f"it is format version {version!r}" in message
    assert f"this version reads format version {FORMAT_VERSION}." in message
    assert message.endswith("Update NetPlanner to open it.")
    assert "does not look like" not in message
    assert any(f"this build reads {FORMAT_VERSION}" in r.getMessage() for r in caplog.records)


def test_a_newer_file_with_fields_this_build_lacks_is_refused_by_version(tmp_path):
    """The case #202 found: a newer file used to fail on an unexpected
    keyword, which said nothing about versions."""
    path = _write(tmp_path, version=FORMAT_VERSION + 1, devices=[{"hologram": True}])
    with pytest.raises(ProjectFileError, match="newer version of NetPlanner"):
        load_project(path)


def test_a_huge_version_is_quoted_short(tmp_path):
    path = tmp_path / "plan.netplan"
    path.write_text('{"format": "netplan", "name": "Lab", "version": 1' + "0" * 400 + "}",
                    encoding="utf-8")
    with pytest.raises(ProjectFileError) as raised:
        load_project(path)
    assert len(str(raised.value)) < 400
    assert "newer version of NetPlanner" in str(raised.value)


@pytest.mark.parametrize("envelope", [{}, {"version": 1}, {"version": 1.0}])
def test_version_one_or_none_opens(tmp_path, envelope):
    assert load_project(_write(tmp_path, **envelope)).name == "Lab"


@pytest.mark.parametrize("version", [0, -1, 1.5, "1", True, None, [1]])
def test_a_version_netplanner_never_writes_is_malformed(tmp_path, version):
    with pytest.raises(ProjectFileError) as raised:
        load_project(_write(tmp_path, version=version))
    message = str(raised.value)
    assert "does not look like a NetPlanner plan" in message
    assert "format version is not one NetPlanner writes" in message

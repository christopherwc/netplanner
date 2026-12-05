"""#202: exports that fail leave the old file, and say which picture failed.

- PDF and PNG are written beside the target and renamed over it, so a
  failure never leaves a truncated file.
- An underlay that can't be drawn is named, with what to do.
- An underlay import whose PNG encode fails is refused, not stored empty.
"""

from __future__ import annotations

import base64
import importlib
import os
from pathlib import Path
from unittest.mock import patch

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from netplanner.domain.entities import Device, DeviceType, Underlay
from netplanner.domain.model import NetworkPlan
from netplanner.errors import ExportError
from netplanner.export.atomic import atomic_path


def _exporter(suffix: str):
    module = importlib.import_module(f"netplanner.export.{suffix}_exporter")
    return getattr(module, f"export_{suffix}")


def _plan() -> NetworkPlan:
    plan = NetworkPlan("Lab")
    plan.add_device(Device(name="sw1", device_type=DeviceType.SWITCH))
    return plan


def _leftovers(folder: Path) -> list[str]:
    return sorted(p.name for p in folder.iterdir() if p.name.endswith(".tmp"))


# ------------------------------------------------------------ atomic writes
def test_atomic_path_replaces_the_target_once_written(tmp_path):
    target = tmp_path / "out.bin"
    target.write_bytes(b"old")
    with atomic_path(target) as tmp:
        assert tmp.parent == tmp_path and tmp != target
        tmp.write_bytes(b"new")
        assert target.read_bytes() == b"old"  # untouched until the end
    assert target.read_bytes() == b"new"
    assert _leftovers(tmp_path) == []


def test_atomic_path_keeps_the_old_file_when_the_write_fails(tmp_path):
    target = tmp_path / "out.bin"
    target.write_bytes(b"old")
    with pytest.raises(RuntimeError), atomic_path(target) as tmp:
        tmp.write_bytes(b"half")
        raise RuntimeError("disk full")
    assert target.read_bytes() == b"old"
    assert _leftovers(tmp_path) == []


def test_atomic_path_reports_the_failure_even_if_cleanup_fails(tmp_path):
    target = tmp_path / "out.bin"
    with patch.object(Path, "unlink", side_effect=OSError("busy")), \
            pytest.raises(RuntimeError, match="disk full"), atomic_path(target):
        raise RuntimeError("disk full")
    assert not target.exists()


@pytest.mark.parametrize("suffix", ["pdf", "png"])
def test_an_export_replaces_the_file(tmp_path, suffix):
    target = tmp_path / f"out.{suffix}"
    target.write_bytes(b"an older export")
    _exporter(suffix)(_plan(), target)
    assert target.read_bytes()[:4] in (b"%PDF", b"\x89PNG")
    assert _leftovers(tmp_path) == []


@pytest.mark.parametrize("suffix", ["pdf", "png"])
def test_a_failed_export_leaves_the_old_file_whole(tmp_path, suffix):
    target = tmp_path / f"out.{suffix}"
    target.write_bytes(b"an older export")
    with patch("netplanner.export.atomic.os.replace", side_effect=OSError(28, "No space")), \
            pytest.raises(ExportError, match="Could not write"):
        _exporter(suffix)(_plan(), target)
    assert target.read_bytes() == b"an older export"
    assert _leftovers(tmp_path) == []


# ------------------------------------------------------ an unreadable underlay
@pytest.mark.parametrize("suffix", ["pdf", "png"])
def test_an_unnamed_underlay_is_still_described(tmp_path, suffix):
    plan = _plan()
    plan.add_underlay(Underlay(name="", image_png_b64=base64.b64encode(b"junk").decode()))
    with pytest.raises(ExportError) as raised:
        _exporter(suffix)(plan, tmp_path / f"out.{suffix}")
    message = str(raised.value)
    assert "an underlay picture could not be drawn: it could not be decoded" in message
    assert message.endswith("Delete it from the canvas, or import the picture again, "
                            "then export")
    assert not (tmp_path / f"out.{suffix}").exists()


def test_a_long_underlay_name_is_cut_but_the_advice_is_kept(tmp_path):
    from netplanner.export.pdf_exporter import export_pdf

    plan = _plan()
    plan.add_underlay(Underlay(name="floor-" + "x" * 300 + ".png",
                               image_png_b64=base64.b64encode(b"junk").decode()))
    with pytest.raises(ExportError) as raised:
        export_pdf(plan, tmp_path / "out.pdf")
    message = str(raised.value)
    assert len(message) < 300
    assert message.endswith("then export")


# ---------------------------------------------------- underlay import encoding
def test_an_underlay_whose_png_encode_fails_is_refused(tmp_path):
    pytest.importorskip("PyQt6", reason="PyQt6 not installed")
    from PyQt6.QtGui import QImage

    from netplanner.errors import UnderlayImportError
    from netplanner.gui.underlay_import import load_underlay

    picture = tmp_path / "floor.png"
    image = QImage(8, 8, QImage.Format.Format_RGB32)
    image.fill(0xFFFFFF)
    assert image.save(str(picture), "PNG")
    with patch("netplanner.gui.underlay_import.QImage.save", return_value=False), \
            pytest.raises(UnderlayImportError) as raised:
        load_underlay(picture, lambda pages: 0)
    assert str(raised.value) == (
        "floor.png was read, but couldn't be stored as a PNG picture (8x8 pixels). "
        "Try saving it as a PNG or JPEG file and importing that."
    )

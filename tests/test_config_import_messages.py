"""#202: what importing, renaming and loading configs says.

- A config with bytes that aren't valid in its encoding is still
  imported, but the user is told the text changed, with the file and
  the count.
- The import failure says "Could not read" once.
- Renaming a config to blank says why nothing changed.
- A stored config format this build doesn't know is logged.
"""

from __future__ import annotations

import codecs
import json
import logging
import os
from unittest.mock import patch

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PyQt6", reason="PyQt6 not installed")

from PyQt6.QtWidgets import QApplication

from netplanner.app.controller import AppController, _counted_replace
from netplanner.domain.entities import ConfigFile, ConfigFormat, Device, DeviceType
from netplanner.gui.dialogs import DevicePropertiesDialog
from netplanner.persistence.repository import _config_from_dict

D = "netplanner.gui.dialogs"


# --------------------------------------------------------- invalid bytes
def test_a_clean_utf8_config_has_no_note(tmp_path):
    path = tmp_path / "r1.cfg"
    path.write_text("hostname r1\n! café � kept\n", encoding="utf-8")
    config, note = AppController.read_config(path)
    assert note is None  # a U+FFFD the file really holds isn't a replacement
    assert config.content.endswith("� kept\n")


def test_latin1_bytes_are_replaced_and_counted(tmp_path, caplog):
    path = tmp_path / "r1.cfg"
    path.write_bytes("hostname r1\ndescription café naïve\n".encode("latin-1"))
    with caplog.at_level(logging.WARNING, logger="netplanner.app.controller"):
        config, note = AppController.read_config(path)
    assert config.content == "hostname r1\ndescription caf� na�ve\n"
    assert note == (
        "r1.cfg: 2 byte sequences that aren't valid UTF-8 were replaced with �. "
        "The file may be in another encoding (Latin-1, say); if the exact text "
        "matters, save it as UTF-8 and import it again."
    )
    assert any("replaced 2 invalid UTF-8 sequence(s)" in r.getMessage()
               for r in caplog.records)


def test_one_replaced_sequence_is_singular(tmp_path):
    path = tmp_path / "r1.cfg"
    path.write_bytes(b"hostname r\xe91\n")
    _, note = AppController.read_config(path)
    assert note is not None
    assert note.startswith("r1.cfg: 1 byte sequence that isn't valid UTF-8 was replaced")


def test_invalid_utf16_is_counted_in_its_own_name(tmp_path):
    path = tmp_path / "r1.cfg"
    # A BOM, text, then a lone low surrogate: invalid UTF-16.
    path.write_bytes(codecs.BOM_UTF16_LE + "hostname r1\n".encode("utf-16-le") + b"\x00\xdc")
    config, note = AppController.read_config(path)
    assert config.content.startswith("hostname r1\n")
    assert note is not None and "valid UTF-16 was replaced" in note


def test_trailing_flash_padding_is_not_a_replacement(tmp_path):
    """0xFF padding passes the binary check as padding, so it isn't
    reported as changed text either (review, #202)."""
    path = tmp_path / "r1.cfg"
    path.write_bytes(b"hostname r1\n" + b"\xff" * 64)
    _, note = AppController.read_config(path)
    assert note is None


def test_a_bad_byte_before_the_padding_still_counts(tmp_path):
    path = tmp_path / "r1.cfg"
    path.write_bytes(b"hostname r\xe91\n" + b"\xff" * 8)
    _, note = AppController.read_config(path)
    assert note is not None and note.startswith("r1.cfg: 1 byte sequence")


def test_a_damaged_utf16_file_isnt_blamed_on_latin1(tmp_path):
    path = tmp_path / "r1.cfg"
    path.write_bytes(codecs.BOM_UTF16_LE + "hostname r1\n".encode("utf-16-le") + b"\x00\xdc")
    _, note = AppController.read_config(path)
    assert note is not None
    assert "Latin-1" not in note
    assert "The file may be cut short or damaged" in note


def test_a_read_error_is_one_warning_line(tmp_path, caplog):
    from netplanner.errors import ConfigImportError

    with caplog.at_level(logging.WARNING, logger="netplanner.app.controller"), \
            pytest.raises(ConfigImportError):
        AppController.read_config(tmp_path / "missing.cfg")
    (record,) = caplog.records
    assert record.levelno == logging.WARNING
    assert record.exc_info is None
    assert "FileNotFoundError" in record.getMessage()


def test_read_config_file_still_returns_the_config(tmp_path):
    path = tmp_path / "r1.cfg"
    path.write_bytes(b"hostname r\xe91\n")
    assert AppController.read_config_file(path).content == "hostname r�1\n"


def test_the_counting_handler_is_for_decoding_only():
    error = UnicodeEncodeError("ascii", "é", 0, 1, "no")
    with pytest.raises(UnicodeEncodeError):
        _counted_replace(error)


# ------------------------------------------------------------- the dialog
@pytest.fixture(scope="module")
def app():
    yield QApplication.instance() or QApplication([])


@pytest.fixture()
def dialog(app):
    device = Device(name="r1", device_type=DeviceType.ROUTER)
    device.configs.append(ConfigFile(filename="run.cfg", content="hostname r1\n"))
    d = DevicePropertiesDialog(device)
    yield d
    d.deleteLater()


def _import(dialog, paths):
    with patch(f"{D}.QFileDialog.getOpenFileNames", return_value=([str(p) for p in paths], "")):
        dialog._configs._import_configs()


def test_the_dialog_tells_the_user_what_was_replaced(dialog, tmp_path):
    bad = tmp_path / "latin.cfg"
    bad.write_bytes("description café\n".encode("latin-1"))
    good = tmp_path / "good.cfg"
    good.write_text("hostname r1\n", encoding="utf-8")
    with patch(f"{D}.PlainMessageBox.information") as info, \
            patch(f"{D}.PlainMessageBox.warning") as warning:
        _import(dialog, [bad, good])
    warning.assert_not_called()
    info.assert_called_once()
    assert info.call_args[0][1] == "Imported with changes"
    assert info.call_args[0][2].startswith("latin.cfg: 1 byte sequence")
    assert [c.filename for c in dialog._configs.result_configs()] == [
        "run.cfg", "latin.cfg", "good.cfg"]


def test_a_clean_import_says_nothing(dialog, tmp_path):
    good = tmp_path / "good.cfg"
    good.write_text("hostname r1\n", encoding="utf-8")
    with patch(f"{D}.PlainMessageBox.information") as info:
        _import(dialog, [good])
    info.assert_not_called()


def test_an_import_failure_says_could_not_read_once(dialog, tmp_path):
    missing = tmp_path / "gone.cfg"
    with patch(f"{D}.PlainMessageBox.warning") as warning:
        _import(dialog, [missing])
    message = warning.call_args[0][2]
    assert message.count("Could not read") == 1
    assert "gone.cfg" in message


def test_a_binary_refusal_is_shown_as_written(dialog, tmp_path):
    binary = tmp_path / "pic.png"
    binary.write_bytes(b"\x89PNG\r\n\x1a\n" + bytes(64))
    with patch(f"{D}.PlainMessageBox.warning") as warning:
        _import(dialog, [binary])
    message = warning.call_args[0][2]
    assert "Could not read" not in message
    assert message.startswith("pic.png doesn't look like a text file")


def test_a_bare_oserror_names_the_file_and_the_reason(dialog, tmp_path):
    path = tmp_path / "r1.cfg"
    with patch("netplanner.app.controller.AppController.read_config",
               side_effect=PermissionError(13, "Permission denied")), \
            patch(f"{D}.PlainMessageBox.warning") as warning:
        _import(dialog, [path])
    message = warning.call_args[0][2]
    assert message.startswith("Could not read ")
    assert "r1.cfg" in message and "Permission denied" in message


@pytest.mark.parametrize("typed", ["", "   "])
def test_renaming_to_blank_is_refused_with_a_reason(dialog, typed):
    dialog._configs._refresh_table(0)
    with patch(f"{D}.QInputDialog.getText", return_value=(typed, True)), \
            patch(f"{D}.PlainMessageBox.warning") as warning:
        dialog._configs._rename_selected()
    warning.assert_called_once()
    assert warning.call_args[0][2] == "A config needs a file name; 'run.cfg' keeps its name."
    assert dialog._configs.result_configs()[0].filename == "run.cfg"


def test_a_cancelled_rename_says_nothing(dialog):
    dialog._configs._refresh_table(0)
    with patch(f"{D}.QInputDialog.getText", return_value=("other.cfg", False)), \
            patch(f"{D}.PlainMessageBox.warning") as warning:
        dialog._configs._rename_selected()
    warning.assert_not_called()
    assert dialog._configs.result_configs()[0].filename == "run.cfg"


def test_a_rename_still_renames(dialog):
    dialog._configs._refresh_table(0)
    with patch(f"{D}.QInputDialog.getText", return_value=(" new.cfg ", True)):
        dialog._configs._rename_selected()
    assert dialog._configs.result_configs()[0].filename == "new.cfg"


# ---------------------------------------------------- an unknown stored format
def test_an_unknown_stored_format_is_logged(caplog):
    data = {"filename": "r1.cfg", "content": "x", "id": "c1", "config_format": "hologram"}
    with caplog.at_level(logging.WARNING, logger="netplanner.persistence.repository"):
        config = _config_from_dict(json.loads(json.dumps(data)))
    assert config.config_format is ConfigFormat.PLAIN_TEXT
    (record,) = caplog.records
    assert record.getMessage() == (
        "Config 'r1.cfg' has a format this build doesn't know, 'hologram'; "
        "reading it as plain text"
    )


def test_a_null_stored_format_is_plain_text_without_a_word(caplog):
    data = {"filename": "r1.cfg", "content": "x", "id": "c1", "config_format": None}
    with caplog.at_level(logging.WARNING, logger="netplanner.persistence.repository"):
        config = _config_from_dict(data)
    assert config.config_format is ConfigFormat.PLAIN_TEXT
    assert not caplog.records


def test_the_notes_box_is_capped(dialog, tmp_path):
    paths = []
    for n in range(8):
        path = tmp_path / f"latin{n}.cfg"
        path.write_bytes("description café\n".encode("latin-1"))
        paths.append(path)
    with patch(f"{D}.PlainMessageBox.information") as info:
        _import(dialog, paths)
    text = info.call_args[0][2]
    assert text.count("byte sequence") == 5
    assert text.endswith("…and 3 more; the log lists them all.")


# ------------------------------------------------------------- log levels
@pytest.mark.parametrize("kind", ["binary", "missing", "huge"])
def test_a_refused_config_is_logged_once_at_warning_or_above(dialog, tmp_path, caplog, kind):
    path = tmp_path / f"{kind}.cfg"
    if kind == "binary":
        path.write_bytes(b"\x89PNG\r\n\x1a\n" + bytes(64))
    elif kind == "huge":
        path.write_text("x")
    huge = patch("netplanner.app.controller.MAX_CONFIG_BYTES", 0) if kind == "huge" else None
    with caplog.at_level(logging.INFO, logger="netplanner"), \
            patch(f"{D}.PlainMessageBox.warning"):
        if huge:
            with huge:
                _import(dialog, [path])
        else:
            _import(dialog, [path])
    serious = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert len(serious) == 1 and serious[0].name == "netplanner.app.controller"
    assert any(r.levelno == logging.INFO and r.getMessage().startswith("Config import skipped")
               for r in caplog.records)

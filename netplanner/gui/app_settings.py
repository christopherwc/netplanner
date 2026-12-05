"""The QSettings store NetPlanner's GUI preferences are persisted to.

Shared by theme.py and recent_files.py so both fall back to the same
physical file rather than each resolving their own.

NETPLANNER_SETTINGS_PATH overrides the OS-default location (the same
role NETPLANNER_LOG_DIR plays for log.py). It exists for test
isolation: QSettings("NetPlanner", "NetPlanner") resolves and caches
its storage path the first time any such object is constructed
anywhere in the process, and QSettings.setPath() calls after that
point are silently ignored for that (format, scope) pair — so
redirecting per test by calling setPath() in a fixture does not work
past the first test that touches the default store. Pointing every
default QSettings at an explicit file via this env var sidesteps that
cache entirely, since Qt keys explicit-path QSettings by their own
path rather than by (format, scope, organization, application).
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

from PyQt6.QtCore import QSettings

from netplanner.permissions import PRIVATE_DIR_MODE, PRIVATE_FILE_MODE, restrict_to_owner
from netplanner.persistence.checks import path_text

logger = logging.getLogger(__name__)

_ENV_OVERRIDE = "NETPLANNER_SETTINGS_PATH"


def default_settings() -> QSettings:
    override = os.environ.get(_ENV_OVERRIDE)
    if override:
        return QSettings(override, QSettings.Format.IniFormat)
    return QSettings("NetPlanner", "NetPlanner")


# What went wrong with the latest preferences write in this process, as
# the window words it, or None if it reached the disk. See write_problem.
_last_problem: str | None = None


def write_problem() -> str | None:
    """Why the latest preferences write didn't reach the disk, worded for
    the window, or None if it did (or none was made).

    QSettings never raises: a settings file it can't write (a read-only
    folder, a full disk, a directory where the file should be) only shows
    in status(), and a changed theme or recent-files list would otherwise
    be lost at exit without a word (#202). status() keeps the first error
    a QSettings object meets, so it can't tell one write from the next;
    this records each write's own outcome instead.
    """
    return _last_problem


def restrict_settings_file(settings: QSettings) -> bool:
    """Narrow the settings file and its directory to owner-only.

    Unlike the plans database and the log directory, QSettings writes
    the preferences file (theme choice, the recent-projects list) under
    the ordinary process umask — typically 0644/0755, readable by every
    other account on the machine. The recent-projects list is absolute
    paths to .netplan files, which can leak a client or project name
    through its directory layout the same way an unstripped config path
    in an export could — see the path-stripping in project_file.py.

    Called after every write rather than once at startup: sync() can
    recreate the file, which would otherwise reset its mode back to the
    umask default.

    Returns whether the write reached the disk; a failed one is logged,
    and write_problem() words it for the window.

    status() keeps the first error the object ever met, so the app makes
    a fresh QSettings for each write (default_settings) and this reads
    its outcome from that. A FormatError is a settings file with lines
    Qt couldn't read; Qt still writes the file, dropping them, so it is
    logged, not reported.
    """
    global _last_problem
    settings.sync()  # flush to disk first — chmod needs the file to exist
    status = settings.status()
    _last_problem = None
    if status is QSettings.Status.FormatError:
        logger.warning("Settings file %s had lines that couldn't be read; they were "
                       "dropped when it was saved", path_text(settings.fileName()))
    elif status is not QSettings.Status.NoError:
        _last_problem = (
            f"Preferences not saved to {path_text(settings.fileName())}: "
            "it couldn't be written. "
            "The theme and recent files will be back to their last saved state "
            "next time NetPlanner starts."
        )
        logger.warning("%s (QSettings status: %s)", _last_problem, status.name)
    path = Path(settings.fileName())
    restrict_to_owner(path, PRIVATE_FILE_MODE)
    restrict_to_owner(path.parent, PRIVATE_DIR_MODE)
    return _last_problem is None

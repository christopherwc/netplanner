"""Filesystem permissions for the files NetPlanner writes.

A plan carries the device configs attached to it, and a device config
carries enable secrets, SNMP community strings, wireless PSKs and RADIUS
keys. The log names every plan, device and path the user touches, which
is a map of someone's network. Both are written under the process umask,
which on a typical Linux account produces 0755 directories and 0644
files — readable by every other account on the machine.

Nothing here is a substitute for not storing a secret. It narrows the
blast radius of storing one, which is the realistic position for a tool
whose whole job is to hold real device configuration.

This module sits beside errors.py and log.py rather than inside a layer:
persistence and logging both need it, and neither should have to import
the other to get it.
"""

from __future__ import annotations

import logging
import stat
from pathlib import Path

logger = logging.getLogger(__name__)

# Owner-only. The directory mode is the load-bearing half for SQLite:
# it writes rollback journals and WAL files beside the database,
# transiently and under its own umask, and there is no moment at which
# this code could chmod them. A private directory covers them anyway.
PRIVATE_DIR_MODE = 0o700
PRIVATE_FILE_MODE = 0o600
# Any of these set means someone other than the owner has some access.
_GROUP_AND_OTHER = 0o077


# Every path restrict_to_owner could not narrow during this run, in the
# order first met. A dict rather than a set keeps that order, so the
# notice lists them the same way every time.
_not_private: dict[Path, None] = {}


def restrict_to_owner(path: Path, mode: int) -> bool:
    """Narrow a path to its owner, warning rather than failing.

    Filesystems without POSIX permissions — a FAT stick, some network
    mounts — cannot honor this. Refusing to start there would trade a
    real confidentiality gain for a total loss of function, so the
    failure is logged instead: the weaker posture becomes visible rather
    than silently assumed.

    What counts is the result, not the chmod, so the mode is read back
    afterwards. Some filesystems report success without changing
    anything (vfat mounted with `quiet`, some CIFS mounts); others
    refuse the chmod but are private already, such as a FAT stick
    mounted with `umask=077`, which reads back 0700 for a 0600 request.
    A path is private when its group and other bits are all clear.

    A path that isn't private, or whose mode can't be read back, is
    recorded for paths_not_private(), so the window can tell the user,
    who never reads the log. A path that isn't there is logged but not
    recorded: nobody can read a file that doesn't exist. Returns whether
    the path is private.
    """
    chmod_error: OSError | None = None
    try:
        path.chmod(mode)
    except FileNotFoundError as exc:
        logger.warning(
            "Could not restrict permissions on %s to %o (%s); it may be "
            "readable by other users on this machine",
            path, mode, exc,
        )
        return False
    except OSError as exc:
        chmod_error = exc
        logger.info("Could not set permissions on %s to %o (%s); checking "
                    "what they are", path, mode, exc)
    try:
        actual = stat.S_IMODE(path.stat().st_mode)
    except FileNotFoundError as exc:
        logger.warning("Could not read back the permissions on %s (%s)", path, exc)
        return False
    except OSError as exc:
        logger.warning(
            "Could not read back the permissions on %s (%s); it may be "
            "readable by other users on this machine",
            path, exc,
        )
        _not_private[path] = None
        return False
    if actual & _GROUP_AND_OTHER:
        logger.warning(
            "Restricting permissions on %s to %o did not take (%s); it is "
            "%o and may be readable by other users on this machine",
            path, mode, chmod_error or "no error reported", actual,
        )
        _not_private[path] = None
        return False
    return True


def paths_not_private() -> list[Path]:
    """The paths restrict_to_owner couldn't narrow in this run, each
    once, in the order first met."""
    return list(_not_private)


def forget_paths_not_private() -> None:
    """Clear the record. For tests, which share one process."""
    _not_private.clear()

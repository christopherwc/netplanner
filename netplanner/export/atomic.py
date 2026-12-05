"""Write an export so a failure can't leave a broken file behind.

The PDF and PNG exporters wrote straight to the chosen path, so a full
disk or a failure halfway through left a truncated file where the old
export, or nothing, had been (#202). The .netplan export already writes
a temporary file beside the target and renames it over the top; this is
the same for writers that want a path rather than text.
"""

from __future__ import annotations

import contextlib
import os
import stat
import tempfile
from collections.abc import Iterator
from pathlib import Path

# Short and fixed, not built from the target's name: a temp name longer
# than the target's could pass the file-name length limit when the
# target's own name is near it.
_TMP_PREFIX = ".np-export-"
_TMP_SUFFIX = ".tmp"


def _mode_for(target: Path) -> int:
    """The permissions the export should end up with: those of the file
    it replaces, or what a plain open() would give a new file under the
    current umask. mkstemp makes every temp file 0600, and the rename
    would otherwise carry that over, so a group-shared export would stop
    being readable by the group after one overwrite."""
    try:
        return stat.S_IMODE(target.stat().st_mode)
    except OSError:
        # Read the umask by setting it and putting it back: the exporters
        # run on the GUI thread, so nothing else is creating files then.
        umask = os.umask(0)
        os.umask(umask)
        return 0o666 & ~umask


@contextlib.contextmanager
def atomic_path(path: Path) -> Iterator[Path]:
    """A temporary path beside `path` to write to; renamed over `path`
    once the block finishes.

    The rename is atomic, so the target is either the old file or the
    whole new one. If the block raises, the temporary file is removed
    and the target is left as it was. A process killed outright midway
    (SIGKILL, power loss) can leave a hidden `.np-export-….tmp` file
    in the folder; nothing else does.

    A symlink is followed, so the file it points to gets the export, as
    it did when exports were written in place, and the link stays a
    link. The export keeps the permissions of the file it replaces.

    Where the folder doesn't let a new file be made but the existing
    target is writable (a read-only shared folder holding one writable
    export, say), the export is written in place, as before, rather than
    refused: an export that might be cut short beats one that can't be
    made at all.
    """
    target = Path(os.path.realpath(path))
    try:
        handle, tmp_name = tempfile.mkstemp(
            dir=target.parent, prefix=_TMP_PREFIX, suffix=_TMP_SUFFIX)
    except PermissionError:
        if not (target.is_file() and os.access(target, os.W_OK)):
            raise
        yield target
        return
    os.close(handle)
    tmp = Path(tmp_name)
    try:
        yield tmp
        with tmp.open("rb+") as written:
            os.fsync(written.fileno())  # the rename is only safe once the data is down
        os.chmod(tmp, _mode_for(target))
        os.replace(tmp, target)
    except BaseException:
        # Leaving a stray temp file behind would be its own small bug;
        # failing to remove it is not worth masking the real error.
        with contextlib.suppress(OSError):
            tmp.unlink()
        raise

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
import tempfile
from collections.abc import Iterator
from pathlib import Path


@contextlib.contextmanager
def atomic_path(path: Path) -> Iterator[Path]:
    """A temporary path beside `path` to write to; renamed over `path`
    once the block finishes.

    The rename is atomic, so the target is either the old file or the
    whole new one. If the block raises, the temporary file is removed
    and the target is left as it was.
    """
    handle, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    os.close(handle)
    tmp = Path(tmp_name)
    try:
        yield tmp
        with tmp.open("rb+") as written:
            os.fsync(written.fileno())  # the rename is only safe once the data is down
        os.replace(tmp, path)
    except BaseException:
        # Leaving a stray temp file behind would be its own small bug;
        # failing to remove it is not worth masking the real error.
        with contextlib.suppress(OSError):
            tmp.unlink()
        raise

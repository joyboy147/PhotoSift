"""Names of the folders PhotoSift creates when it segregates images."""

from __future__ import annotations

import stat
from pathlib import Path

BUCKET_MARKER = ".photosift-output"
BUCKET_NAMES: tuple[str, ...] = ("safe", "review", "delete")


def is_generated_bucket(path: Path) -> bool:
    try:
        return stat.S_ISREG((path / BUCKET_MARKER).lstat().st_mode)
    except OSError:
        # Let the scanner report inaccessible directories during traversal.
        return False

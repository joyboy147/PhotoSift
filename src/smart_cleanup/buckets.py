"""Names of the folders PhotoSift creates when it segregates images."""

from __future__ import annotations

BUCKET_NAMES: tuple[str, ...] = ("safe", "review", "delete")


def is_bucket_name(name: str) -> bool:
    """True if ``name`` is a segregation folder name (case-insensitive)."""
    return name.lower() in BUCKET_NAMES

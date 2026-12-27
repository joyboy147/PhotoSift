from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal


FolderRole = Literal["reference", "cleanup"]


@dataclass(frozen=True, slots=True)
class FileIdentity:
    device: int
    inode: int
    size: int
    modified_ns: int
    changed_ns: int


@dataclass(frozen=True, slots=True)
class ImageRecord:
    path: Path
    root: Path
    role: FolderRole
    size_bytes: int
    modified_ns: int
    width: int
    height: int
    image_format: str
    content_hash: str
    identity: FileIdentity | None = field(default=None, repr=False, compare=False)


@dataclass(frozen=True, slots=True)
class ScanFailure:
    path: Path
    reason: str


@dataclass(frozen=True, slots=True)
class DuplicateGroup:
    content_hash: str
    files: tuple[ImageRecord, ...]

    @property
    def recoverable_bytes(self) -> int:
        """Maximum bytes recoverable while retaining one copy."""
        if len(self.files) < 2:
            return 0
        sizes = sorted((item.size_bytes for item in self.files), reverse=True)
        return sum(sizes) - sizes[0]


@dataclass(frozen=True, slots=True)
class ScanResult:
    root: Path
    role: FolderRole
    images: tuple[ImageRecord, ...]
    failures: tuple[ScanFailure, ...]


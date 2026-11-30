from __future__ import annotations

import hashlib
import os
from collections.abc import Iterator
from pathlib import Path

from PIL import Image, UnidentifiedImageError

from smart_cleanup.buckets import is_bucket_name
from smart_cleanup.models import FolderRole, ImageRecord, ScanFailure, ScanResult


SUPPORTED_EXTENSIONS = frozenset({".jpg", ".jpeg", ".png", ".webp"})
HASH_CHUNK_SIZE = 1024 * 1024


def _candidate_files(root: Path, *, skip_buckets: bool = False) -> Iterator[Path]:
    """Yield supported regular files without following directory symlinks."""
    for current, directories, filenames in os.walk(root, followlinks=False):
        directories[:] = sorted(
            name
            for name in directories
            if not (Path(current) / name).is_symlink()
            and not (skip_buckets and is_bucket_name(name))
        )
        for name in sorted(filenames):
            path = Path(current) / name
            if path.suffix.lower() in SUPPORTED_EXTENSIONS and not path.is_symlink():
                yield path


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        while chunk := source.read(HASH_CHUNK_SIZE):
            digest.update(chunk)
    return digest.hexdigest()


def inspect_image(path: Path, root: Path, role: FolderRole) -> ImageRecord:
    stat = path.stat()
    with Image.open(path) as image:
        image_format = (image.format or path.suffix.removeprefix(".")).upper()
        width, height = image.size
        image.verify()

    if width <= 0 or height <= 0:
        raise ValueError("image has invalid dimensions")

    return ImageRecord(
        path=path.resolve(),
        root=root,
        role=role,
        size_bytes=stat.st_size,
        modified_ns=stat.st_mtime_ns,
        width=width,
        height=height,
        image_format=image_format,
        content_hash=sha256_file(path),
    )


def scan_folder(folder: str | Path, role: FolderRole = "cleanup") -> ScanResult:
    root = Path(folder).expanduser().resolve()
    if not root.exists():
        raise FileNotFoundError(f"folder does not exist: {root}")
    if not root.is_dir():
        raise NotADirectoryError(f"path is not a folder: {root}")
    if role not in {"reference", "cleanup"}:
        raise ValueError(f"unsupported folder role: {role}")

    images: list[ImageRecord] = []
    failures: list[ScanFailure] = []
    for path in _candidate_files(root, skip_buckets=role == "cleanup"):
        try:
            images.append(inspect_image(path, root, role))
        except (
            OSError,
            ValueError,
            EOFError,
            SyntaxError,
            Image.DecompressionBombError,
            UnidentifiedImageError,
        ) as error:
            failures.append(
                ScanFailure(
                    path=path.resolve(), reason=str(error) or type(error).__name__
                )
            )

    return ScanResult(
        root=root,
        role=role,
        images=tuple(images),
        failures=tuple(failures),
    )


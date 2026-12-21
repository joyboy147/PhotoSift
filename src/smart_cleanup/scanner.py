from __future__ import annotations

import hashlib
import os
import threading
from collections.abc import Iterator
from pathlib import Path

from PIL import Image, UnidentifiedImageError

from smart_cleanup.buckets import is_bucket_name
from smart_cleanup.models import FolderRole, ImageRecord, ScanFailure, ScanResult
from smart_cleanup.progress import OperationCancelled, ProgressCallback, ProgressUpdate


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


def scan_folder(
    folder: str | Path,
    role: FolderRole = "cleanup",
    *,
    progress: ProgressCallback | None = None,
    cancel_event: threading.Event | None = None,
) -> ScanResult:
    root = Path(folder).expanduser().resolve()
    if not root.exists():
        raise FileNotFoundError(f"folder does not exist: {root}")
    if not root.is_dir():
        raise NotADirectoryError(f"path is not a folder: {root}")
    if role not in {"reference", "cleanup"}:
        raise ValueError(f"unsupported folder role: {role}")

    if progress is not None:
        progress(ProgressUpdate(stage="Discovering images"))
    candidates = list(_candidate_files(root, skip_buckets=role == "cleanup"))
    total_bytes = 0
    for path in candidates:
        try:
            total_bytes += path.stat().st_size
        except OSError:
            pass
    images: list[ImageRecord] = []
    failures: list[ScanFailure] = []
    processed_bytes = 0
    for index, path in enumerate(candidates, 1):
        if cancel_event is not None and cancel_event.is_set():
            raise OperationCancelled("Analysis cancelled safely between images.")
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
        try:
            processed_bytes += path.stat().st_size
        except OSError:
            pass
        if progress is not None:
            progress(
                ProgressUpdate(
                    stage="Scanning and hashing",
                    completed=index,
                    total=len(candidates),
                    processed_bytes=processed_bytes,
                    total_bytes=total_bytes,
                    succeeded=len(images),
                    failed=len(failures),
                    detail=path.name,
                )
            )

    return ScanResult(
        root=root,
        role=role,
        images=tuple(images),
        failures=tuple(failures),
    )


from __future__ import annotations

import hashlib
import os
import threading
from collections.abc import Callable, Iterator
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from pathlib import Path

from PIL import Image, UnidentifiedImageError

from smart_cleanup.buckets import is_bucket_name
from smart_cleanup.models import FolderRole, ImageRecord, ScanFailure, ScanResult
from smart_cleanup.progress import (
    OperationCancelled,
    PauseController,
    ProgressCallback,
    ProgressUpdate,
)
from smart_cleanup.runtime import recommended_profile


SUPPORTED_EXTENSIONS = frozenset({".jpg", ".jpeg", ".png", ".webp"})
HASH_CHUNK_SIZE = 1024 * 1024


def _candidate_files(
    root: Path, *, skip_buckets: bool = False,
    on_error: Callable[[OSError], None] | None = None,
) -> Iterator[Path]:
    """Yield supported regular files without following directory symlinks."""
    for current, directories, filenames in os.walk(root, onerror=on_error, followlinks=False):
        directories[:] = sorted(
            name
            for name in directories
            if not (Path(current) / name).is_symlink()
            and not (skip_buckets and is_bucket_name(name))
        )
        for name in sorted(filenames):
            path = Path(current) / name
            if (
                path.suffix.lower() in SUPPORTED_EXTENSIONS
                and not path.is_symlink()
                and path.is_file()
            ):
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
    pause_controller: PauseController | None = None,
    workers: int | None = None,
    max_in_flight: int | None = None,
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
    profile = recommended_profile()
    worker_count = profile.scan_workers if workers is None else workers
    if worker_count < 1:
        raise ValueError("scan workers must be at least 1")
    in_flight_limit = (
        profile.max_in_flight_files if max_in_flight is None else max_in_flight
    )
    if in_flight_limit < worker_count:
        raise ValueError("max in-flight files must be at least the worker count")

    total_bytes = 0
    images: list[ImageRecord] = []
    failures: list[ScanFailure] = []
    processed_bytes = 0
    completed = 0
    discovered = 0
    def record_walk_error(error: OSError) -> None:
        path = Path(error.filename) if error.filename else root
        failures.append(ScanFailure(path=path, reason=error.strerror or str(error)))

    candidates = _candidate_files(
        root, skip_buckets=role == "cleanup", on_error=record_walk_error,
    )
    exhausted = False
    pending: dict[Future[ImageRecord], tuple[Path, int]] = {}
    expected_errors = (
        OSError,
        ValueError,
        EOFError,
        SyntaxError,
        Image.DecompressionBombError,
        UnidentifiedImageError,
    )

    def check_control() -> None:
        if pause_controller is not None:
            pause_controller.wait_if_paused(cancel_event)
        if cancel_event is not None and cancel_event.is_set():
            raise OperationCancelled("Analysis cancelled safely between images.")

    def fill(executor: ThreadPoolExecutor) -> None:
        nonlocal discovered, exhausted, total_bytes
        while not exhausted and len(pending) < in_flight_limit:
            check_control()
            try:
                path = next(candidates)
            except StopIteration:
                exhausted = True
                return
            try:
                size = path.stat().st_size
            except OSError:
                size = 0
            discovered += 1
            total_bytes += size
            pending[executor.submit(inspect_image, path, root, role)] = (path, size)

    with ThreadPoolExecutor(
        max_workers=worker_count,
        thread_name_prefix="photosift-scan",
    ) as executor:
        fill(executor)
        while pending:
            check_control()
            finished, _ = wait(tuple(pending), return_when=FIRST_COMPLETED)
            for future in finished:
                path, size = pending.pop(future)
                try:
                    images.append(future.result())
                except expected_errors as error:
                    failures.append(
                        ScanFailure(
                            path=path.resolve(),
                            reason=str(error) or type(error).__name__,
                        )
                    )
                completed += 1
                processed_bytes += size
                if progress is not None:
                    progress(
                        ProgressUpdate(
                            stage="Scanning and hashing",
                            completed=completed,
                            total=discovered if exhausted else None,
                            processed_bytes=processed_bytes,
                            total_bytes=total_bytes if exhausted else None,
                            succeeded=len(images),
                            failed=len(failures),
                            detail=path.name,
                        )
                    )
                check_control()
            fill(executor)

    images.sort(key=lambda item: str(item.path))
    failures.sort(key=lambda item: str(item.path))
    if progress is not None:
        progress(
            ProgressUpdate(
                stage="Scanning and hashing",
                completed=completed,
                total=discovered,
                processed_bytes=processed_bytes,
                total_bytes=total_bytes,
                succeeded=len(images),
                failed=len(failures),
            )
        )

    return ScanResult(
        root=root,
        role=role,
        images=tuple(images),
        failures=tuple(failures),
    )


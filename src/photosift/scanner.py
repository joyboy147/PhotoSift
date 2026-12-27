from __future__ import annotations

import hashlib
import os
import stat
import threading
from collections.abc import Callable, Iterator
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from pathlib import Path

from PIL import Image, UnidentifiedImageError

from photosift.buckets import is_generated_bucket
from photosift.models import FileIdentity, FolderRole, ImageRecord, ScanFailure, ScanResult
from photosift.progress import (
    OperationCancelled,
    PauseController,
    ProgressCallback,
    ProgressUpdate,
)
from photosift.runtime import recommended_profile


SUPPORTED_EXTENSIONS = frozenset({".jpg", ".jpeg", ".png", ".webp"})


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
            and not (skip_buckets and is_generated_bucket(Path(current) / name))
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
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def _file_identity(info: os.stat_result) -> FileIdentity:
    if not stat.S_ISREG(info.st_mode):
        raise ValueError("image is not a regular file")
    return FileIdentity(
        info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns,
    )


def require_unchanged_image(image: ImageRecord) -> None:
    """Reject inference if the current file differs from the scanned image."""
    identity = _file_identity(image.path.lstat())
    if image.identity is not None and identity != image.identity:
        raise ValueError("image changed after discovery")
    # Windows ctime is a creation timestamp on current Python releases.
    if (image.identity is None or os.name == "nt") and sha256_file(image.path) != image.content_hash:
        raise ValueError("image content changed after discovery")


def describe_unreadable(path: Path) -> str:
    """Explain, in plain words, why a file with an image extension cannot be opened."""
    try:
        with path.open("rb") as source:
            head = source.read(512)
    except OSError as error:
        return error.strerror or "the file could not be read"
    if not head:
        return "the file is empty (0 bytes); it was probably not copied completely"
    if not head.strip(b"\0"):
        return "the file contains only blank data; it is damaged or was not copied completely"
    if head[4:8] == b"ftyp":
        return "this is a HEIC/AVIF photo or a video, not the format its name says (not supported)"
    for signature, kind in (
        (b"%PDF", "a PDF document"),
        (b"PK\x03\x04", "a ZIP or Office document"),
        (b"\xd0\xcf\x11\xe0", "an old Office document"),
        (b"GIF8", "a GIF image"),
    ):
        if head.startswith(signature):
            return f"this is actually {kind} with the wrong file extension"
    if head.lstrip().lower().startswith((b"<!doctype", b"<html")):
        return "this is a saved web page, not an image (the download probably failed)"
    return "not a valid image; the file is damaged or in an unsupported format"


def inspect_image(path: Path, root: Path, role: FolderRole) -> ImageRecord:
    # scan_folder already resolves the root. Direct callers may supply a
    # relative directory or a Windows short-name alias.
    if not root.is_absolute() or (os.name == "nt" and "~" in str(root)):
        root = root.resolve()
    identity = _file_identity(path.lstat())
    with path.open("rb") as source:
        opened = _file_identity(os.fstat(source.fileno()))
        # On Windows the handle and pathname can expose different metadata.
        # Compare each snapshot with its own source and verify the bytes below.
        if opened != identity and (os.name != "nt" or opened.size != identity.size):
            raise ValueError("image changed while opening")
        with Image.open(source) as image:
            image_format = (image.format or path.suffix.removeprefix(".")).upper()
            width, height = image.size
            image.verify()
        source.seek(0)
        content_hash = hashlib.file_digest(source, "sha256").hexdigest()
        if _file_identity(os.fstat(source.fileno())) != opened:
            raise ValueError("image changed while scanning")
    if opened != identity and sha256_file(path) != content_hash:
        raise ValueError("image content changed while scanning")
    resolved = path.resolve()
    if _file_identity(path.lstat()) != identity or not resolved.is_relative_to(root):
        raise ValueError("image changed location while scanning")

    if width <= 0 or height <= 0:
        raise ValueError("image has invalid dimensions")

    return ImageRecord(
        path=resolved,
        root=root,
        role=role,
        size_bytes=identity.size,
        modified_ns=identity.modified_ns,
        width=width,
        height=height,
        image_format=image_format,
        content_hash=content_hash,
        identity=identity,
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
                            reason=(
                                describe_unreadable(path)
                                if isinstance(error, UnidentifiedImageError)
                                else str(error) or type(error).__name__
                            ),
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


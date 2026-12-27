from __future__ import annotations

import shutil
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Mapping

from smart_cleanup.buckets import BUCKET_MARKER, BUCKET_NAMES as _BUCKET_NAMES, is_generated_bucket
from smart_cleanup.cleanup import ImageRecommendation
from smart_cleanup.decisions import UserDecision
from smart_cleanup.scanner import sha256_file
from smart_cleanup.progress import OperationCancelled, PauseController, ProgressCallback, ProgressUpdate


SegregationMode = Literal["copy", "move"]
SegregationLayout = Literal["nested", "root", "external"]
LAYOUTS: tuple[SegregationLayout, ...] = ("nested", "root", "external")
SegregationBucket = Literal["safe", "review", "delete"]
BUCKET_NAMES: tuple[SegregationBucket, ...] = _BUCKET_NAMES  # type: ignore[assignment]
VISUAL_FOLDER_NAMES = {
    "photo_like": "photo-like",
    "document_like": "document-like",
    "forwarded_graphic": "forwarded-graphics",
    "uncertain": "uncertain",
}


@dataclass(frozen=True, slots=True)
class SegregationResult:
    mode: SegregationMode
    completed: tuple[tuple[Path, Path], ...]
    skipped: tuple[tuple[Path, str], ...]
    failed: tuple[tuple[Path, str], ...]
    cancelled: bool = False


def bucket_for(
    recommendation: ImageRecommendation, decision: UserDecision | None
) -> SegregationBucket:
    if decision == "keep":
        return "safe"
    if decision == "review":
        return "review"
    if decision == "delete":
        return "delete"
    if recommendation.category == "important":
        return "safe"
    if recommendation.category == "suggested_for_deletion":
        return "delete"
    return "review"


REVIEW_GROUPS = ("likely-remove", "unsure", "likely-keep")


def review_group(recommendation: ImageRecommendation) -> str:
    """Split Review by how likely a photo is to be clutter.

    This only orders the manual review; it never suggests removal by itself.
    """
    uncertain_reasons = ("Analysis was incomplete", "Low-light", "Backlit")
    if any(
        marker in reason
        for reason in recommendation.reasons
        for marker in uncertain_reasons
    ):
        return "unsure"
    has_text_layout = recommendation.visual_type in {"document_like", "forwarded_graphic"}
    if recommendation.face_count:
        return "unsure" if has_text_layout else "likely-keep"
    return "likely-remove" if has_text_layout else "unsure"


def _available_destination(
    requested: Path, content_hash: str, mode: SegregationMode
) -> tuple[Path | None, str | None]:
    if not requested.exists() and not requested.is_symlink():
        return requested, None
    if mode == "copy" and not requested.is_symlink() and requested.is_file():
        try:
            if sha256_file(requested) == content_hash:
                return None, "an identical copy already exists"
        except OSError:
            pass

    index = 1
    while True:
        candidate = requested.with_name(
            f"{requested.stem} ({index}){requested.suffix}"
        )
        if not candidate.exists() and not candidate.is_symlink():
            return candidate, None
        if mode == "copy" and not candidate.is_symlink() and candidate.is_file():
            try:
                if sha256_file(candidate) == content_hash:
                    return None, "an identical copy already exists"
            except OSError:
                pass
        index += 1


def _copy_verified(source: Path, destination: Path, expected_hash: str) -> None:
    created = False
    try:
        with source.open("rb") as input_file, destination.open("xb") as output_file:
            created = True
            shutil.copyfileobj(input_file, output_file)
        shutil.copystat(source, destination)
        if sha256_file(destination) != expected_hash:
            raise ValueError("copied file failed content verification")
    except Exception:
        if created:
            try:
                destination.unlink()
            except FileNotFoundError:
                pass
        raise


def _choose_bucket_folder(requested: Path) -> Path:
    """Reuse owned or empty output folders and leave ordinary folders intact."""
    candidate = requested
    suffix = 1
    while candidate.is_dir() and not candidate.is_symlink():
        if is_generated_bucket(candidate) or next(candidate.iterdir(), None) is None:
            break
        candidate = requested.with_name(f"{requested.name} ({suffix})")
        suffix += 1
    return candidate


def external_destination_overlaps_source(
    destination: Path, source_roots: tuple[Path, ...],
) -> bool:
    """Check potential output branches as well as the selected destination."""
    for root in source_roots:
        if destination == root or root in destination.parents:
            return True
        for bucket in BUCKET_NAMES:
            requested = destination / bucket
            try:
                actual = _choose_bucket_folder(requested)
            except OSError:
                # Per-file organization can report inaccessible destinations.
                actual = requested
            for folder in (requested, actual):
                if folder == root or root in folder.parents or folder in root.parents:
                    return True
    return False


def _prepare_output_folder(folder: Path, root: Path) -> None:
    """Create output directories without reusing a symlink at any level."""
    current = root
    for part in folder.relative_to(root).parts:
        current /= part
        if current.is_symlink():
            raise ValueError(f"segregation folder is a symbolic link: {current}")
        if current.exists() and not current.is_dir():
            raise ValueError(f"segregation folder name is used by a file: {current}")
        current.mkdir(exist_ok=True)


def segregate_recommendations(
    cleanup_root: str | Path,
    recommendations: tuple[ImageRecommendation, ...],
    decisions: Mapping[Path, UserDecision],
    *,
    mode: SegregationMode = "copy",
    layout: SegregationLayout = "nested",
    destination_root: str | Path | None = None,
    source_prefix: str | None = None,
    visual_subfolders: bool = False,
    review_subfolders: bool = False,
    progress: ProgressCallback | None = None,
    cancel_event: threading.Event | None = None,
    pause_controller: PauseController | None = None,
) -> SegregationResult:
    if mode not in {"copy", "move"}:
        raise ValueError(f"unsupported segregation mode: {mode}")
    if layout not in LAYOUTS:
        raise ValueError(f"unsupported segregation layout: {layout}")
    root = Path(cleanup_root).expanduser().resolve()
    if not root.is_dir():
        raise NotADirectoryError(f"cleanup folder does not exist: {root}")
    external_root: Path | None = None
    if layout == "external":
        if destination_root is None:
            raise ValueError("a separate destination folder is required")
        raw_destination = Path(destination_root).expanduser()
        if raw_destination.is_symlink():
            raise ValueError("the separate destination cannot be a symbolic link")
        external_root = raw_destination.resolve()
        if external_destination_overlaps_source(external_root, (root,)):
            raise ValueError(
                "the separate destination must not be inside or route files into the cleanup folder"
            )
        if source_prefix is not None:
            prefix_path = Path(source_prefix)
            if (
                not source_prefix.strip()
                or prefix_path.is_absolute()
                or len(prefix_path.parts) != 1
                or source_prefix in {".", ".."}
            ):
                raise ValueError("source prefix must be one safe folder name")

    completed: list[tuple[Path, Path]] = []
    skipped: list[tuple[Path, str]] = []
    failed: list[tuple[Path, str]] = []
    total_bytes = sum(item.image.size_bytes for item in recommendations)
    processed_bytes = 0
    cancelled = False
    if progress is not None:
        progress(
            ProgressUpdate(
                stage="Preparing organized folders",
                total=len(recommendations),
                total_bytes=total_bytes,
            )
        )

    def report_item(index: int, recommendation: ImageRecommendation) -> None:
        nonlocal processed_bytes
        processed_bytes += recommendation.image.size_bytes
        if progress is None:
            return
        progress(
            ProgressUpdate(
                stage="Organizing files",
                completed=index,
                total=len(recommendations),
                processed_bytes=processed_bytes,
                total_bytes=total_bytes,
                succeeded=len(completed),
                skipped=len(skipped),
                failed=len(failed),
                detail=recommendation.image.path.name,
            )
        )

    for index, recommendation in enumerate(recommendations, 1):
        if pause_controller is not None:
            try:
                pause_controller.wait_if_paused(cancel_event)
            except OperationCancelled:
                cancelled = True
                break
        if cancel_event is not None and cancel_event.is_set():
            cancelled = True
            break
        source = recommendation.image.path
        if source.resolve() != source:
            failed.append((source, "source location changed after analysis"))
            report_item(index, recommendation)
            continue
        try:
            relative = source.relative_to(root)
        except ValueError:
            failed.append((source, "file is outside the cleanup folder"))
            report_item(index, recommendation)
            continue
        parents = source.parents[:len(relative.parts) - 1]
        if any(is_generated_bucket(parent) for parent in parents):
            skipped.append((source, "file is already inside a segregation folder"))
            report_item(index, recommendation)
            continue

        bucket = bucket_for(recommendation, decisions.get(source))
        try:
            if not source.is_file():
                raise FileNotFoundError("source file no longer exists")
            if sha256_file(source) != recommendation.image.content_hash:
                raise ValueError("source content changed after analysis")
            if layout == "nested":
                folder_anchor = root
                base_bucket = _choose_bucket_folder(source.parent / bucket)
                relative_output = Path(source.name)
            else:
                output_root = external_root if layout == "external" else root
                assert output_root is not None
                folder_anchor = output_root
                base_bucket = _choose_bucket_folder(output_root / bucket)
                relative_output = Path(source_prefix) / relative if source_prefix else relative
            bucket_folder = base_bucket
            if review_subfolders and bucket == "review":
                bucket_folder /= review_group(recommendation)
            if visual_subfolders:
                bucket_folder /= VISUAL_FOLDER_NAMES[recommendation.visual_type]
            requested = bucket_folder / relative_output
            if layout == "external":
                folder_anchor.mkdir(parents=True, exist_ok=True)
            _prepare_output_folder(base_bucket, folder_anchor)
            if not is_generated_bucket(base_bucket):
                (base_bucket / BUCKET_MARKER).touch(exist_ok=False)
            if requested.parent != base_bucket:
                _prepare_output_folder(requested.parent, folder_anchor)
            destination, skip_reason = _available_destination(
                requested, recommendation.image.content_hash, mode
            )
            if destination is None:
                skipped.append((source, skip_reason or "destination already exists"))
                report_item(index, recommendation)
                continue
            _copy_verified(source, destination, recommendation.image.content_hash)
            if mode == "move":
                try:
                    if (
                        source.resolve() != source
                        or sha256_file(source) != recommendation.image.content_hash
                    ):
                        raise ValueError("source changed during the move")
                    source.unlink()
                except (OSError, ValueError) as error:
                    raise ValueError(f"{error}. A verified copy remains at {destination}") from error
        except Exception as error:
            failed.append((source, str(error)))
        else:
            completed.append((source, destination))
        report_item(index, recommendation)

    result = SegregationResult(
        mode=mode,
        completed=tuple(completed),
        skipped=tuple(skipped),
        failed=tuple(failed),
        cancelled=cancelled,
    )
    if progress is not None:
        progress(
            ProgressUpdate(
                stage="Organization cancelled" if cancelled else "Organization complete",
                completed=len(completed) + len(skipped) + len(failed),
                total=len(recommendations),
                processed_bytes=processed_bytes,
                total_bytes=total_bytes,
                succeeded=len(completed),
                skipped=len(skipped),
                failed=len(failed),
            )
        )
    return result

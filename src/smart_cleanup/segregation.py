from __future__ import annotations

import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Mapping

from smart_cleanup.buckets import BUCKET_NAMES as _BUCKET_NAMES, is_bucket_name
from smart_cleanup.cleanup import ImageRecommendation
from smart_cleanup.decisions import UserDecision
from smart_cleanup.scanner import sha256_file


SegregationMode = Literal["copy", "move"]
SegregationLayout = Literal["nested", "root"]
LAYOUTS: tuple[SegregationLayout, ...] = ("nested", "root")
SegregationBucket = Literal["safe", "review", "delete"]
BUCKET_NAMES: tuple[SegregationBucket, ...] = _BUCKET_NAMES  # type: ignore[assignment]


@dataclass(frozen=True, slots=True)
class SegregationResult:
    mode: SegregationMode
    completed: tuple[tuple[Path, Path], ...]
    skipped: tuple[tuple[Path, str], ...]
    failed: tuple[tuple[Path, str], ...]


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


def _available_destination(
    requested: Path, content_hash: str, mode: SegregationMode
) -> tuple[Path | None, str | None]:
    if not requested.exists():
        return requested, None
    if mode == "copy" and requested.is_file():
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
        if not candidate.exists():
            return candidate, None
        if mode == "copy" and candidate.is_file():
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


def _prepare_bucket_folder(folder: Path, root: Path) -> None:
    """Create or safely reuse a real bucket directory inside the cleanup root."""
    if folder.is_symlink():
        raise ValueError(f"segregation folder is a symbolic link: {folder}")
    if folder.exists() and not folder.is_dir():
        raise ValueError(f"segregation folder name is used by a file: {folder}")
    folder.mkdir(exist_ok=True)
    try:
        folder.resolve().relative_to(root)
    except ValueError as error:
        raise ValueError(
            f"segregation folder is outside the cleanup folder: {folder}"
        ) from error


def segregate_recommendations(
    cleanup_root: str | Path,
    recommendations: tuple[ImageRecommendation, ...],
    decisions: Mapping[Path, UserDecision],
    *,
    mode: SegregationMode = "copy",
    layout: SegregationLayout = "nested",
) -> SegregationResult:
    if mode not in {"copy", "move"}:
        raise ValueError(f"unsupported segregation mode: {mode}")
    if layout not in LAYOUTS:
        raise ValueError(f"unsupported segregation layout: {layout}")
    root = Path(cleanup_root).expanduser().resolve()
    if not root.is_dir():
        raise NotADirectoryError(f"cleanup folder does not exist: {root}")

    completed: list[tuple[Path, Path]] = []
    skipped: list[tuple[Path, str]] = []
    failed: list[tuple[Path, str]] = []
    for recommendation in recommendations:
        source = recommendation.image.path.resolve()
        try:
            relative = source.relative_to(root)
        except ValueError:
            failed.append((source, "file is outside the cleanup folder"))
            continue
        if any(is_bucket_name(part) for part in relative.parts[:-1]):
            skipped.append((source, "file is already inside a segregation folder"))
            continue

        bucket = bucket_for(recommendation, decisions.get(source))
        if layout == "nested":
            bucket_folder = source.parent / bucket
            requested = bucket_folder / source.name
        else:
            bucket_folder = root / bucket
            requested = bucket_folder / relative
        try:
            if not source.is_file():
                raise FileNotFoundError("source file no longer exists")
            if sha256_file(source) != recommendation.image.content_hash:
                raise ValueError("source content changed after analysis")
            _prepare_bucket_folder(bucket_folder, root)
            requested.parent.mkdir(parents=True, exist_ok=True)
            destination, skip_reason = _available_destination(
                requested, recommendation.image.content_hash, mode
            )
            if destination is None:
                skipped.append((source, skip_reason or "destination already exists"))
                continue
            if mode == "copy":
                _copy_verified(source, destination, recommendation.image.content_hash)
            else:
                shutil.move(str(source), str(destination))
                if sha256_file(destination) != recommendation.image.content_hash:
                    raise ValueError("moved file failed content verification")
        except Exception as error:
            failed.append((source, str(error)))
        else:
            completed.append((source, destination))

    return SegregationResult(
        mode=mode,
        completed=tuple(completed),
        skipped=tuple(skipped),
        failed=tuple(failed),
    )

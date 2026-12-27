from __future__ import annotations

import json
import sqlite3
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Literal

from smart_cleanup.backends import AnalysisBackend, OpenCvCpuBackend
from smart_cleanup.database import ScanDatabase, connect_database
from smart_cleanup.duplicates import find_exact_duplicates
from smart_cleanup.face_store import FaceCache
from smart_cleanup.faces import FaceEngine, FaceMatch, best_protected_match
from smart_cleanup.lighting import LightingSignals, analyse_lighting
from smart_cleanup.lighting_store import LightingCache
from smart_cleanup.models import ImageRecord, ScanResult
from smart_cleanup.people_store import PeopleStore
from smart_cleanup.scanner import require_unchanged_image, scan_folder
from smart_cleanup.content import (
    ContentEngine,
    ContentSignals,
    VisualType,
    classify_visual_type,
)
from smart_cleanup.content_store import ContentCache
from smart_cleanup.performance import PerformanceRecorder, PerformanceReport
from smart_cleanup.progress import (
    OperationCancelled,
    PauseController,
    ProgressCallback,
    ProgressUpdate,
)


RecommendationCategory = Literal[
    "important", "review", "suggested_for_deletion"
]


@dataclass(frozen=True, slots=True)
class CleanupPolicy:
    keep_photo_like: bool = False
    deletion_for_forwards: bool = True
    deletion_for_duplicates: bool = True
    clean_forwarded_clutter: bool = False
    text_cleanup: bool = False


@dataclass(frozen=True, slots=True)
class ImageRecommendation:
    image: ImageRecord
    category: RecommendationCategory
    face_count: int
    best_match: FaceMatch | None
    reasons: tuple[str, ...]
    duplicate_of: Path | None = None
    content_signals: ContentSignals | None = None
    face_boxes: tuple[tuple[float, float, float, float, float], ...] = ()
    visual_type: VisualType = "photo_like"
    matched_people: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class CleanupSummary:
    scan_id: int
    cleanup_run_id: int
    result: ScanResult
    recommendations: tuple[ImageRecommendation, ...]
    analysed_images: int
    cached_images: int
    performance: PerformanceReport | None = None
    backend_id: str = "unknown"

    def count(self, category: RecommendationCategory) -> int:
        return sum(item.category == category for item in self.recommendations)

    @property
    def suggested_deletion_bytes(self) -> int:
        return sum(
            item.image.size_bytes
            for item in self.recommendations
            if item.category == "suggested_for_deletion"
        )


def _strongest_match(
    observations: tuple,
    protected: dict[str, list[tuple[float, ...]]],
    threshold: float,
) -> FaceMatch | None:
    matches = [
        match
        for observation in observations
        if (match := best_protected_match(observation.embedding, protected, threshold))
        is not None
    ]
    return max(matches, key=lambda item: item.similarity, default=None)


def _matched_people(
    observations: tuple,
    protected: dict[str, list[tuple[float, ...]]],
    threshold: float,
) -> tuple[str, ...]:
    matches = (
        best_protected_match(observation.embedding, protected, threshold)
        for observation in observations
    )
    return tuple(sorted({m.cluster_id for m in matches if m is not None and m.is_confident}))


def _persist_cleanup_run(
    database_path: str | Path,
    scan_id: int,
    model_key: str,
    match_threshold: float,
    recommendations: tuple[ImageRecommendation, ...],
) -> int:
    database = ScanDatabase(database_path)
    database.initialize()
    with connect_database(database.path) as connection:
        connection.execute("PRAGMA foreign_keys = ON")
        cursor = connection.execute(
            """
            INSERT INTO cleanup_analysis_runs(scan_id, model_key, match_threshold)
            VALUES (?, ?, ?)
            """,
            (scan_id, model_key, match_threshold),
        )
        run_id = int(cursor.lastrowid)
        connection.executemany(
            """
            INSERT INTO cleanup_recommendations(
                run_id, absolute_path, content_hash, category, face_count,
                best_person, best_similarity, visual_type, reasons_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                (
                    run_id,
                    str(item.image.path),
                    item.image.content_hash,
                    item.category,
                    item.face_count,
                    None if item.best_match is None else item.best_match.cluster_id,
                    None if item.best_match is None else item.best_match.similarity,
                    item.visual_type,
                    json.dumps(item.reasons),
                )
                for item in recommendations
            ),
        )
        return run_id


def analyse_cleanup_folder(
    folder: str | Path,
    database_path: str | Path,
    engine: FaceEngine,
    *,
    match_threshold: float = 0.45,
    content_engine: ContentEngine | None = None,
    lighting_analyser: Callable[[Path], LightingSignals] = analyse_lighting,
    progress: ProgressCallback | None = None,
    cancel_event: threading.Event | None = None,
    pause_controller: PauseController | None = None,
    backend: AnalysisBackend | None = None,
    scan_workers: int | None = None,
    performance_recorder: PerformanceRecorder | None = None,
    result_callback: Callable[[ImageRecommendation], None] | None = None,
    policy: CleanupPolicy = CleanupPolicy(),
    protected_person_ids: frozenset[int] | None = None,
) -> CleanupSummary:
    if not -1.0 <= match_threshold <= 1.0:
        raise ValueError("match threshold must be between -1 and 1")
    active_backend = backend or OpenCvCpuBackend(
        engine,
        content_engine,
        lighting_analyser,
    )
    recorder = performance_recorder or PerformanceRecorder()
    protected: dict[str, list[tuple[float, ...]]] = {}
    compatible_keys = getattr(
        active_backend,
        "compatible_face_model_keys",
        (active_backend.face_model_key,),
    )
    people = PeopleStore(database_path)
    for model_key in compatible_keys:
        embeddings_by_person = people.load_protected_embeddings(model_key, person_ids=protected_person_ids)
        for person_id, embeddings in embeddings_by_person.items():
            protected.setdefault(person_id, []).extend(embeddings)
    if not protected:
        raise ValueError("no protected people exist; confirm reference clusters first")

    started = time.perf_counter()
    result = scan_folder(
        folder,
        role="cleanup",
        progress=progress,
        cancel_event=cancel_event,
        pause_controller=pause_controller,
        workers=scan_workers,
    )
    recorder.record(
        "scan_and_hash",
        time.perf_counter() - started,
        items=len(result.images) + len(result.failures),
        bytes_processed=sum(image.size_bytes for image in result.images),
    )
    if cancel_event is not None and cancel_event.is_set():
        raise OperationCancelled("Analysis cancelled before results were saved.")
    if progress is not None:
        progress(ProgressUpdate(stage="Saving scan results"))
    with recorder.stage(
        "persist_scan",
        items=len(result.images),
        bytes_processed=sum(image.size_bytes for image in result.images),
    ):
        scan_id = ScanDatabase(database_path).save_scan(
            result.root, result.role, result.images, result.failures
        )
    cache = FaceCache(database_path)
    content_cache = (
        ContentCache(database_path)
        if active_backend.content_model_key is not None
        else None
    )
    lighting_key = getattr(active_backend, "lighting_cache_key", None)
    lighting_cache = LightingCache(database_path) if lighting_key else None
    analysed_images = 0
    cached_images = 0
    analysis_failures = 0
    recommendations: list[ImageRecommendation] = []
    changed_paths: set[Path] = set()

    total_bytes = sum(image.size_bytes for image in result.images)
    processed_bytes = 0
    stage_seconds = {
        "decode": 0.0,
        "face_analysis": 0.0,
        "lighting_analysis": 0.0,
        "content_analysis": 0.0,
    }
    for index, image in enumerate(result.images, 1):
        if pause_controller is not None:
            pause_controller.wait_if_paused(cancel_event)
        if cancel_event is not None and cancel_event.is_set():
            raise OperationCancelled("Analysis cancelled safely between images.")
        analysis_errors: list[str] = []

        decoded_image = None
        observations = None
        lighting = None
        content_signals = None
        face_cache_key = getattr(active_backend, "face_cache_key", active_backend.face_model_key)
        content_cache_key = getattr(active_backend, "content_cache_key", active_backend.content_model_key)
        complete_cache_hit = False
        pending_lighting = False
        started = time.perf_counter()
        try:
            require_unchanged_image(image)
        except (OSError, ValueError) as error:
            changed_paths.add(image.path)
            analysis_errors.append(f"Image could not be rechecked: {error}")
        stage_seconds["decode"] += time.perf_counter() - started
        if lighting_cache is not None and image.path not in changed_paths:
            try:
                lighting = lighting_cache.load(image.content_hash, lighting_key)
                if lighting is not None:
                    observations = cache.load(image.content_hash, face_cache_key)
                    if content_cache is not None:
                        content_signals = content_cache.load(image.content_hash, content_cache_key or "")
                    complete_cache_hit = observations is not None and (
                        content_cache is None or content_signals is not None
                    )
            except (OSError, ValueError, sqlite3.Error):
                # Retry through the standard analysis path, which reports model-cache errors.
                observations = content_signals = None
        started = time.perf_counter()
        try:
            if image.path not in changed_paths and not complete_cache_hit:
                decoded_image = active_backend.decode(image.path)
        except Exception as error:
            analysis_errors.append(f"Image decode failed: {error}")
        finally:
            stage_seconds["decode"] += time.perf_counter() - started

        pending_faces = False
        face_cache_hit = complete_cache_hit
        if decoded_image is not None:
            try:
                if observations is None:
                    observations = cache.load(image.content_hash, face_cache_key)
                if observations is None:
                    started = time.perf_counter()
                    observations = active_backend.analyse_faces(
                        image.path, decoded_image
                    )
                    stage_seconds["face_analysis"] += time.perf_counter() - started
                    face_cache_key = getattr(active_backend, "face_cache_key", active_backend.face_model_key)
                    pending_faces = True
                else:
                    face_cache_hit = True
            except Exception as error:
                observations = ()
                analysis_errors.append(f"Face analysis failed: {error}")

        if decoded_image is not None and lighting is None:
            started = time.perf_counter()
            try:
                lighting = active_backend.analyse_lighting(image.path, decoded_image)
                pending_lighting = lighting_cache is not None
            except Exception as error:
                analysis_errors.append(f"Lighting analysis failed: {error}")
            finally:
                stage_seconds["lighting_analysis"] += time.perf_counter() - started
        current_content_key = getattr(active_backend, "content_cache_key", active_backend.content_model_key)
        if current_content_key != content_cache_key:
            content_signals = None
            content_cache_key = current_content_key
        pending_content = False
        if decoded_image is not None and content_cache is not None and content_cache_key is not None:
            try:
                if content_signals is None:
                    content_signals = content_cache.load(image.content_hash, content_cache_key or "")
                if content_signals is None:
                    started = time.perf_counter()
                    content_signals = active_backend.analyse_content(
                        image.path, decoded_image
                    )
                    stage_seconds["content_analysis"] += (
                        time.perf_counter() - started
                    )
                    content_cache_key = getattr(active_backend, "content_cache_key", active_backend.content_model_key)
                    pending_content = content_signals is not None
            except Exception as error:
                analysis_errors.append(f"Text analysis failed: {error}")
                content_signals = None
        if image.path not in changed_paths:
            try:
                require_unchanged_image(image)
            except (OSError, ValueError) as error:
                changed_paths.add(image.path)
                analysis_errors.append(f"Image could not be rechecked: {error}")
        if image.path in changed_paths or (decoded_image is None and not complete_cache_hit):
            observations = ()
            content_signals = None
            lighting = None
        else:
            try:
                if pending_faces:
                    cache.save(image.content_hash, face_cache_key, observations)
                    analysed_images += 1
                elif face_cache_hit:
                    cached_images += 1
                if pending_content and content_cache is not None and content_signals is not None:
                    content_cache.save(image.content_hash, content_cache_key or "", content_signals)
            except Exception as error:
                analysis_errors.append(f"Analysis cache could not be saved: {error}")
            if pending_lighting and lighting_cache is not None and lighting is not None:
                try:
                    lighting_cache.save(image.content_hash, lighting_key, lighting)
                except (OSError, ValueError, sqlite3.Error):
                    pass  # Lighting cache availability does not change the result.
        observations = observations or ()
        lighting_reasons: tuple[str, ...] = ()
        if lighting is not None:
            if lighting.low_light:
                lighting_reasons = ("Low-light image; manual review recommended",)
            elif lighting.backlit:
                lighting_reasons = ("Backlit image; manual review recommended",)
        best_match = _strongest_match(observations, protected, match_threshold)
        matched_people = _matched_people(observations, protected, match_threshold)
        visual_type = classify_visual_type(content_signals)
        if analysis_errors:
            visual_type = "uncertain"
            analysis_failures += 1
            category: RecommendationCategory = "review"
            reasons = tuple(analysis_errors) + (
                "Analysis was incomplete; manual review required",
            )
        elif best_match is not None and best_match.is_confident:
            category: RecommendationCategory = "important"
            reasons = (
                f"Protected person match: {best_match.cluster_id}",
                f"Match similarity: {best_match.similarity:.3f}",
            )
            if len(matched_people) > 1:
                reasons += (f"People matched in this photo: {', '.join(matched_people)}",)
        elif (
            policy.text_cleanup
            and observations
            and not lighting_reasons
            and content_signals is not None
            and (content_signals.document_risk or content_signals.likely_text_graphic)
            and 4 <= content_signals.text_region_count <= 30
            and content_signals.text_area_ratio >= 0.15
            and content_signals.mean_text_score >= 0.92
            and all(
                face.box[2] * face.box[3] <= 0.015 * image.width * image.height
                for face in observations
            )
        ):
            category = "suggested_for_deletion"
            reasons = (
                "Strong text layout with only small faces; folder text cleanup is enabled",
                f"Detected text regions: {content_signals.text_region_count}",
            )
        elif (
            policy.text_cleanup and not observations and lighting_reasons
            and content_signals is not None
            and (content_signals.document_risk or content_signals.likely_text_graphic)
            and 4 <= content_signals.text_region_count <= 12
            and content_signals.text_area_ratio >= 0.20
            and content_signals.mean_text_score >= 0.95
        ):
            category = "suggested_for_deletion"
            reasons = (
                "Strong text layout despite difficult lighting; folder text cleanup is enabled",
                f"Detected text regions: {content_signals.text_region_count}",
            )
        elif content_signals is not None and content_signals.document_risk:
            folder_rule_applies = (
                policy.text_cleanup and not observations and not lighting_reasons
                and content_signals.text_region_count >= 3
                and content_signals.text_area_ratio >= 0.06
                and (
                    content_signals.mean_text_score >= 0.85
                    # A page full of handwriting scores lower per line than
                    # print, so the amount of text stands in for confidence.
                    or (
                        content_signals.text_region_count >= 12
                        and content_signals.text_area_ratio >= 0.12
                        and content_signals.mean_text_score >= 0.78
                    )
                )
            )
            category = "suggested_for_deletion" if folder_rule_applies else "review"
            reasons = (
                "Clear text-heavy layout; folder text cleanup is enabled"
                if folder_rule_applies
                else "Text-heavy document-like image; manual review required",
                f"Detected text regions: {content_signals.text_region_count}",
            )
            if content_signals.likely_text_graphic and not folder_rule_applies:
                reasons = ("Forwarded-looking graphic with document-like text; check before marking", *reasons[1:])
            if policy.text_cleanup and not folder_rule_applies:
                if observations:
                    explanation = "Folder text cleanup: a face was detected, so check this image"
                elif lighting_reasons:
                    explanation = "Folder text cleanup: text evidence is too weak for difficult lighting"
                else:
                    explanation = (
                        "Folder text cleanup: text evidence did not meet the cutoff "
                        f"({content_signals.text_region_count} text lines, "
                        f"{content_signals.text_area_ratio:.0%} of the image, "
                        f"confidence {content_signals.mean_text_score:.2f})"
                    )
                reasons = (explanation, *reasons)
            if not folder_rule_applies:
                reasons += lighting_reasons
        elif lighting_reasons:
            # Keep the ordinary forwarded-graphic rule behind the lighting check.
            category = "review"
            reasons = lighting_reasons + (
                (f"Faces detected: {len(observations)}; match is uncertain",)
                if observations
                else ("No face detected, which is unreliable in poor lighting",)
            )
        elif content_signals is not None and content_signals.likely_text_graphic:
            # A small face inside a strongly text-led graphic may be part of
            # the artwork. Keep portrait-sized faces and document layouts in Review.
            incidental_faces = policy.clean_forwarded_clutter and (
                content_signals.text_area_ratio >= 0.08
                and all(
                    face.box[2] * face.box[3] <= 0.06 * image.width * image.height
                    for face in observations
                )
            )
            category = (
                "suggested_for_deletion"
                if policy.deletion_for_forwards and (not observations or incidental_faces)
                else "review"
            )
            reasons = (
                "Likely quotation or meme based on high-confidence text layout"
                if category == "suggested_for_deletion"
                else "Forwarded-looking image requires review under this policy or because a face was detected",
                f"Detected text regions: {content_signals.text_region_count}",
                f"Text area: {content_signals.text_area_ratio:.1%}",
            )
        elif (
            policy.keep_photo_like
            and visual_type == "photo_like"
            and content_signals is not None
            and content_signals.text_region_count <= 1
            and content_signals.text_area_ratio <= 0.01
        ):
            category = "important"
            reasons = ("Kept by the photo-like image policy; little or no text detected",)
        elif observations:
            category = "review"
            if best_match is None:
                reasons = ("Face detected, but no protected examples are available",)
            else:
                reasons = (
                    "Face detected, but protected-person match is uncertain",
                    f"Best similarity: {best_match.similarity:.3f}",
                )
        else:
            category = "review"
            reasons = ("No face detected; absence of a protected face is not a deletion reason",)

        visual_reason = {
            "photo_like": "Visual type: Photo-like (no text or only minor text)",
            "document_like": "Visual type: Document-like (dense structured text layout)",
            "forwarded_graphic": "Visual type: Forwarded graphic (prominent text layout)",
            "uncertain": "Visual type: Uncertain (borderline or incomplete text evidence)",
        }[visual_type]

        recommendation = ImageRecommendation(
                image=image,
                category=category,
                face_count=len(observations),
                best_match=best_match,
                reasons=reasons + (visual_reason,),
                content_signals=content_signals,
                face_boxes=tuple(
                    (*observation.box, observation.confidence)
                    for observation in observations
                ),
                visual_type=visual_type,
                matched_people=matched_people,
            )
        recommendations.append(recommendation)
        if result_callback is not None:
            result_callback(recommendation)
        processed_bytes += image.size_bytes
        if progress is not None:
            progress(
                ProgressUpdate(
                    stage="Analyzing faces and content",
                    completed=index,
                    total=len(result.images),
                    processed_bytes=processed_bytes,
                    total_bytes=total_bytes,
                    succeeded=len(recommendations),
                    failed=analysis_failures,
                    detail=image.path.name,
                )
            )

    for stage_name, seconds in stage_seconds.items():
        recorder.record(
            stage_name,
            seconds,
            items=len(result.images),
            bytes_processed=total_bytes,
        )

    if progress is not None:
        progress(
            ProgressUpdate(
                stage="Finding exact duplicates",
                completed=0,
                total=1,
            )
        )
    if cancel_event is not None and cancel_event.is_set():
        raise OperationCancelled("Analysis cancelled before duplicate detection.")
    by_path = {item.image.path: index for index, item in enumerate(recommendations)}
    with recorder.stage("duplicate_detection", items=len(result.images)):
        for duplicate_group in find_exact_duplicates(
            tuple(image for image in result.images if image.path not in changed_paths)
        ):
            keeper = min(duplicate_group.files, key=lambda item: str(item.path))
            keeper_index = by_path[keeper.path]
            keeper_recommendation = recommendations[keeper_index]
            recommendations[keeper_index] = replace(
                keeper_recommendation,
                reasons=keeper_recommendation.reasons
                + (f"Retained copy for {len(duplicate_group.files)} exact duplicates",),
            )
            for duplicate in duplicate_group.files:
                if duplicate.path == keeper.path:
                    continue
                index = by_path[duplicate.path]
                prior = recommendations[index]
                protected_in_cleanup_mode = (
                    (policy.clean_forwarded_clutter or policy.text_cleanup)
                    and prior.best_match is not None
                    and prior.best_match.is_confident
                )
                recommendations[index] = replace(
                    prior,
                    category=(
                        "suggested_for_deletion"
                        if policy.deletion_for_duplicates and not protected_in_cleanup_mode
                        else prior.category
                    ),
                    duplicate_of=keeper.path,
                    reasons=prior.reasons + (
                        "Exact duplicate",
                        f"Retained copy: {keeper.path}",
                    ),
                )

    ordered = tuple(sorted(recommendations, key=lambda item: str(item.image.path)))
    if progress is not None:
        progress(ProgressUpdate(stage="Saving recommendations"))
    if cancel_event is not None and cancel_event.is_set():
        raise OperationCancelled("Analysis cancelled before recommendations were saved.")
    with recorder.stage("persist_recommendations", items=len(ordered)):
        cleanup_run_id = _persist_cleanup_run(
            database_path,
            scan_id,
            active_backend.face_model_key,
            match_threshold,
            ordered,
        )
    summary = CleanupSummary(
        scan_id=scan_id,
        cleanup_run_id=cleanup_run_id,
        result=result,
        recommendations=ordered,
        analysed_images=analysed_images,
        cached_images=cached_images,
        performance=recorder.report(),
        backend_id=active_backend.capabilities.backend_id,
    )
    if progress is not None:
        progress(
            ProgressUpdate(
                stage="Analysis complete",
                completed=len(result.images),
                total=len(result.images),
                processed_bytes=total_bytes,
                total_bytes=total_bytes,
                succeeded=len(recommendations),
                failed=len(result.failures),
            )
        )
    return summary


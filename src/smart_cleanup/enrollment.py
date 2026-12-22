from __future__ import annotations

import math
import threading
from dataclasses import dataclass
from pathlib import Path

from smart_cleanup.database import ScanDatabase
from smart_cleanup.face_store import FaceCache
from smart_cleanup.faces import Embedding, FaceEngine, FaceObservation, cosine_similarity
from smart_cleanup.models import ImageRecord, ScanResult
from smart_cleanup.scanner import scan_folder
from smart_cleanup.people_store import PeopleStore
from smart_cleanup.progress import (
    OperationCancelled, PauseController, ProgressCallback, ProgressUpdate,
)


@dataclass(frozen=True, slots=True)
class FaceSample:
    image: ImageRecord
    face_index: int
    observation: FaceObservation


@dataclass(frozen=True, slots=True)
class PersonCluster:
    cluster_id: str
    samples: tuple[FaceSample, ...]

    @property
    def representative(self) -> FaceSample:
        return max(
            self.samples,
            key=lambda sample: (
                sample.observation.confidence,
                sample.observation.box[2] * sample.observation.box[3],
            ),
        )


@dataclass(frozen=True, slots=True)
class EnrollmentSummary:
    scan_id: int
    enrollment_run_id: int
    result: ScanResult
    clusters: tuple[PersonCluster, ...]
    analysed_images: int
    cached_images: int

    @property
    def face_count(self) -> int:
        return sum(len(cluster.samples) for cluster in self.clusters)

    @property
    def images_with_faces(self) -> int:
        return len(
            {
                sample.image.path
                for cluster in self.clusters
                for sample in cluster.samples
            }
        )


def _normalized_mean(embeddings: list[Embedding]) -> Embedding:
    dimensions = len(embeddings[0])
    if any(len(item) != dimensions for item in embeddings):
        raise ValueError("face embeddings have inconsistent dimensions")
    mean = tuple(
        sum(embedding[index] for embedding in embeddings) / len(embeddings)
        for index in range(dimensions)
    )
    magnitude = math.sqrt(sum(value * value for value in mean))
    if magnitude == 0:
        raise ValueError("face cluster centroid has zero magnitude")
    return tuple(value / magnitude for value in mean)


def cluster_face_samples(
    samples: tuple[FaceSample, ...], threshold: float = 0.45
) -> tuple[PersonCluster, ...]:
    """Greedily cluster faces against normalized centroids.

    The conservative threshold may split one person into multiple clusters.
    That is safer than merging different people; the UI will support manual
    merging, particularly for age-separated appearances.
    """
    if not -1.0 <= threshold <= 1.0:
        raise ValueError("similarity threshold must be between -1 and 1")

    working: list[list[FaceSample]] = []
    centroids: list[Embedding] = []
    ordered = sorted(samples, key=lambda item: (str(item.image.path), item.face_index))
    for sample in ordered:
        if not working:
            working.append([sample])
            centroids.append(_normalized_mean([sample.observation.embedding]))
            continue

        scores = [
            cosine_similarity(sample.observation.embedding, centroid)
            for centroid in centroids
        ]
        best_index = max(range(len(scores)), key=scores.__getitem__)
        if scores[best_index] >= threshold:
            working[best_index].append(sample)
            centroids[best_index] = _normalized_mean(
                [item.observation.embedding for item in working[best_index]]
            )
        else:
            working.append([sample])
            centroids.append(_normalized_mean([sample.observation.embedding]))

    return tuple(
        PersonCluster(cluster_id=f"person-{index:03d}", samples=tuple(cluster))
        for index, cluster in enumerate(working, start=1)
    )


def enroll_reference_folder(
    folder: str | Path,
    database_path: str | Path,
    engine: FaceEngine,
    *,
    similarity_threshold: float = 0.45,
    progress: ProgressCallback | None = None,
    cancel_event: threading.Event | None = None,
    pause_controller: PauseController | None = None,
) -> EnrollmentSummary:
    def checkpoint() -> None:
        if pause_controller is not None:
            pause_controller.wait_if_paused(cancel_event)
        if cancel_event is not None and cancel_event.is_set():
            raise OperationCancelled("Finding people was cancelled.")

    result = scan_folder(
        folder, role="reference", progress=progress,
        cancel_event=cancel_event, pause_controller=pause_controller,
    )
    checkpoint()
    scan_id = ScanDatabase(database_path).save_scan(
        result.root, result.role, result.images, result.failures
    )
    cache = FaceCache(database_path)

    analysed_images = 0
    cached_images = 0
    samples: list[FaceSample] = []
    seen_samples: set[tuple[str, int]] = set()
    total = len(result.images)
    if progress is not None:
        progress(ProgressUpdate("Finding faces", total=total))
    for completed, image in enumerate(result.images, 1):
        checkpoint()
        observations = cache.load(image.content_hash, engine.model_key)
        if observations is None:
            observations = engine.analyse(image.path)
            cache.save(image.content_hash, engine.model_key, observations)
            analysed_images += 1
        else:
            cached_images += 1
        for index, observation in enumerate(observations):
            sample_key = (image.content_hash, index)
            if sample_key in seen_samples:
                continue
            seen_samples.add(sample_key)
            samples.append(
                FaceSample(image=image, face_index=index, observation=observation)
            )
        if progress is not None:
            progress(ProgressUpdate(
                "Finding faces", completed=completed, total=total,
                detail=image.path.name,
            ))

    checkpoint()
    if progress is not None:
        progress(ProgressUpdate("Grouping people"))
    clusters = cluster_face_samples(tuple(samples), threshold=similarity_threshold)
    checkpoint()
    if progress is not None:
        progress(ProgressUpdate("Saving detected groups"))
    enrollment_run_id = PeopleStore(database_path).save_enrollment(
        scan_id, engine.model_key, similarity_threshold, clusters
    )
    return EnrollmentSummary(
        scan_id=scan_id,
        enrollment_run_id=enrollment_run_id,
        result=result,
        clusters=clusters,
        analysed_images=analysed_images,
        cached_images=cached_images,
    )


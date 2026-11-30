from __future__ import annotations

import math
import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, Sequence

from smart_cleanup.image_io import decode_opencv_image


Embedding = tuple[float, ...]


@dataclass(frozen=True, slots=True)
class FaceObservation:
    box: tuple[float, float, float, float]
    confidence: float
    embedding: Embedding


@dataclass(frozen=True, slots=True)
class FaceMatch:
    cluster_id: str
    similarity: float
    is_confident: bool


class FaceEngine(Protocol):
    @property
    def model_key(self) -> str: ...

    def analyse(self, image_path: str | Path) -> tuple[FaceObservation, ...]: ...


def cosine_similarity(left: Sequence[float], right: Sequence[float]) -> float:
    if len(left) != len(right) or not left:
        raise ValueError("embeddings must be non-empty and have equal dimensions")
    dot = sum(a * b for a, b in zip(left, right, strict=True))
    left_norm = math.sqrt(sum(value * value for value in left))
    right_norm = math.sqrt(sum(value * value for value in right))
    if left_norm == 0 or right_norm == 0:
        raise ValueError("embedding cannot have zero magnitude")
    return dot / (left_norm * right_norm)


def best_protected_match(
    embedding: Sequence[float],
    protected_clusters: dict[str, Sequence[Sequence[float]]],
    threshold: float,
) -> FaceMatch | None:
    """Find the strongest example match without claiming identity certainty."""
    best_cluster: str | None = None
    best_score = -1.0
    for cluster_id, examples in protected_clusters.items():
        for example in examples:
            score = cosine_similarity(embedding, example)
            if score > best_score:
                best_cluster = cluster_id
                best_score = score

    if best_cluster is None:
        return None
    return FaceMatch(
        cluster_id=best_cluster,
        similarity=best_score,
        is_confident=best_score >= threshold,
    )


class OpenCvFaceEngine:
    """CPU-first YuNet detector and SFace-compatible embedding engine.

    OpenCV is imported lazily so folder scanning still works when the optional
    native runtime or model files have not yet been installed.
    """

    def __init__(
        self,
        detector_model: str | Path,
        recognizer_model: str | Path,
        *,
        max_inference_edge: int = 1280,
        detection_threshold: float = 0.92,
        nms_threshold: float = 0.25,
        min_face_size: int = 16,
    ) -> None:
        if max_inference_edge < 320:
            raise ValueError("max_inference_edge must be at least 320")
        if min_face_size < 10:
            raise ValueError("min_face_size must be at least 10 pixels")
        self.detector_model = Path(detector_model).expanduser().resolve()
        self.recognizer_model = Path(recognizer_model).expanduser().resolve()
        for model in (self.detector_model, self.recognizer_model):
            if not model.is_file():
                raise FileNotFoundError(f"face model does not exist: {model}")

        try:
            import cv2
            import numpy as np
        except ImportError as error:
            raise RuntimeError(
                "OpenCV face runtime is unavailable; install project dependencies"
            ) from error

        self._cv2 = cv2
        self._np = np
        self._max_edge = max_inference_edge
        self._model_key = self._build_model_key(
            max_inference_edge, detection_threshold, nms_threshold, min_face_size
        )
        self._min_face_size = min_face_size
        self._detector = cv2.FaceDetectorYN_create(
            str(self.detector_model),
            "",
            (320, 320),
            detection_threshold,
            nms_threshold,
            5000,
        )
        self._recognizer = cv2.FaceRecognizerSF_create(
            str(self.recognizer_model), ""
        )

    def _build_model_key(
        self,
        max_inference_edge: int,
        detection_threshold: float,
        nms_threshold: float,
        min_face_size: int,
    ) -> str:
        digest = hashlib.sha256()
        for path in (self.detector_model, self.recognizer_model):
            with path.open("rb") as source:
                while chunk := source.read(1024 * 1024):
                    digest.update(chunk)
        digest.update(
            (
                f"edge={max_inference_edge};det={detection_threshold};"
                f"nms={nms_threshold};min={min_face_size}"
            ).encode()
        )
        return f"opencv-yunet-sface:{digest.hexdigest()}"

    @property
    def model_key(self) -> str:
        return self._model_key

    def analyse(self, image_path: str | Path) -> tuple[FaceObservation, ...]:
        cv2 = self._cv2
        image = decode_opencv_image(cv2, self._np, image_path)

        original_height, original_width = image.shape[:2]
        largest_edge = max(original_width, original_height)
        scale = min(1.0, self._max_edge / largest_edge)
        if scale < 1.0:
            inference_image = cv2.resize(
                image,
                (round(original_width * scale), round(original_height * scale)),
                interpolation=cv2.INTER_AREA,
            )
        else:
            inference_image = image

        height, width = inference_image.shape[:2]
        self._detector.setInputSize((width, height))
        _, faces = self._detector.detect(inference_image)
        if faces is None:
            return ()

        filtered_faces = self._filter_detections(faces)
        observations: list[FaceObservation] = []
        inverse_scale = 1.0 / scale
        for detected in filtered_faces:
            original_face = detected.copy()
            original_face[:14] *= inverse_scale
            aligned = self._recognizer.alignCrop(image, original_face)
            feature = self._recognizer.feature(aligned).flatten()
            embedding = tuple(float(value) for value in feature)
            observations.append(
                FaceObservation(
                    box=tuple(float(value) for value in original_face[:4]),
                    confidence=float(detected[-1]),
                    embedding=embedding,
                )
            )
        return tuple(observations)

    @staticmethod
    def _iou(left: object, right: object) -> float:
        lx, ly, lw, lh = (float(left[index]) for index in range(4))  # type: ignore[index]
        rx, ry, rw, rh = (float(right[index]) for index in range(4))  # type: ignore[index]
        x1 = max(lx, rx)
        y1 = max(ly, ry)
        x2 = min(lx + lw, rx + rw)
        y2 = min(ly + lh, ry + rh)
        intersection = max(0.0, x2 - x1) * max(0.0, y2 - y1)
        union = lw * lh + rw * rh - intersection
        return 0.0 if union <= 0 else intersection / union

    def _filter_detections(self, faces: object) -> list[object]:
        candidates = [
            row
            for row in faces  # type: ignore[union-attr]
            if float(row[2]) >= self._min_face_size
            and float(row[3]) >= self._min_face_size
        ]
        candidates.sort(key=lambda row: float(row[-1]), reverse=True)
        accepted: list[object] = []
        for candidate in candidates:
            if all(self._iou(candidate, prior) < 0.25 for prior in accepted):
                accepted.append(candidate)
        return accepted


from __future__ import annotations

import math
import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, Sequence

from smart_cleanup.image_io import decode_opencv_image
from smart_cleanup.lighting import LOW_LIGHT_MEDIAN_LUMA, measure_lighting


Embedding = tuple[float, ...]
DEFAULT_FACE_CONFIDENCE = 0.875

# Second detection pass, used only for low-light images (docs/low-light.md).
LOW_LIGHT_DETECTION_THRESHOLD = 0.85
LOW_LIGHT_TARGET_MEDIAN = 0.45
LOW_LIGHT_MIN_GAMMA = 0.35
ROTATION_RETRY_ANGLES = (-30, 30, -90, 90, 180)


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
        detection_threshold: float = DEFAULT_FACE_CONFIDENCE,
        nms_threshold: float = 0.25,
        min_face_size: int = 16,
        low_light_detection_threshold: float | None = LOW_LIGHT_DETECTION_THRESHOLD,
        dnn_backend: int | None = None,
        dnn_target: int | None = None,
        runtime_label: str = "cpu",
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
        self._detection_threshold = detection_threshold
        # Never stricter than the threshold used for the normal pass.
        self._low_light_threshold = (
            None
            if low_light_detection_threshold is None
            else min(detection_threshold, low_light_detection_threshold)
        )
        self._runtime_label = runtime_label
        self._model_key = self._build_model_key(
            max_inference_edge, detection_threshold, nms_threshold, min_face_size
        )
        compatible_keys = [self._model_key]
        if runtime_label in {"cpu", "opencv-cpu"}:
            compatible_keys.extend(
                self._build_model_key(
                    max_inference_edge,
                    detection_threshold,
                    nms_threshold,
                    min_face_size,
                    forced_runtime_tag=alias,
                )
                for alias in ("cpu", "opencv-cpu")
            )
        if self._low_light_threshold is not None:
            # New detection behaviour must not reuse previously cached results.
            settings = (
                f"{self._model_key};low={self._low_light_threshold};"
                f"luma={LOW_LIGHT_MEDIAN_LUMA};target={LOW_LIGHT_TARGET_MEDIAN};"
                f"gamma={LOW_LIGHT_MIN_GAMMA}"
            )
            self._model_key = (
                "opencv-yunet-sface:" + hashlib.sha256(settings.encode()).hexdigest()
            )
            compatible_keys = [
                "opencv-yunet-sface:"
                + hashlib.sha256(
                    (
                        f"{key};low={self._low_light_threshold};"
                        f"luma={LOW_LIGHT_MEDIAN_LUMA};target={LOW_LIGHT_TARGET_MEDIAN};"
                        f"gamma={LOW_LIGHT_MIN_GAMMA}"
                    ).encode()
                ).hexdigest()
                for key in compatible_keys
            ]
        # Retry previously cached misses while keeping old protected embeddings usable.
        self._model_key = "opencv-yunet-sface:" + hashlib.sha256(
            f"{self._model_key};rotate={ROTATION_RETRY_ANGLES}".encode()
        ).hexdigest()
        base_key = self._model_key
        self._model_key += f";opencv={cv2.__version__}"
        self._compatible_model_keys = tuple(dict.fromkeys([self._model_key, base_key, *compatible_keys]))
        self._min_face_size = min_face_size
        detector_args = [
            str(self.detector_model),
            "",
            (320, 320),
            detection_threshold,
            nms_threshold,
            5000,
        ]
        recognizer_args = [str(self.recognizer_model), ""]
        if dnn_backend is not None and dnn_target is not None:
            detector_args.extend((dnn_backend, dnn_target))
            recognizer_args.extend((dnn_backend, dnn_target))
        self._detector = cv2.FaceDetectorYN_create(*detector_args)
        self._recognizer = cv2.FaceRecognizerSF_create(*recognizer_args)

    def _build_model_key(
        self,
        max_inference_edge: int,
        detection_threshold: float,
        nms_threshold: float,
        min_face_size: int,
        forced_runtime_tag: str | None = None,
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
        # Preserve the historical CPU key so existing protected-person
        # embeddings remain usable after execution-mode support is installed.
        # Accelerated results keep a distinct key because small numerical
        # differences between DNN backends must never be mixed silently.
        runtime_tag = forced_runtime_tag
        if runtime_tag is None and self._runtime_label not in {"cpu", "opencv-cpu"}:
            runtime_tag = self._runtime_label
        if runtime_tag is not None:
            digest.update(f"runtime={runtime_tag}".encode())
        return f"opencv-yunet-sface:{digest.hexdigest()}"

    @property
    def model_key(self) -> str:
        return self._model_key

    @property
    def compatible_model_keys(self) -> tuple[str, ...]:
        return self._compatible_model_keys

    def analyse(self, image_path: str | Path) -> tuple[FaceObservation, ...]:
        image = decode_opencv_image(self._cv2, self._np, image_path)
        return self.analyse_image(image)

    def analyse_image(self, image: object) -> tuple[FaceObservation, ...]:
        """Analyse an already-decoded BGR image for shared CPU pipelines."""
        cv2 = self._cv2
        original_height, original_width = image.shape[:2]
        largest_edge = max(original_width, original_height)
        scale = min(1.0, self._max_edge / largest_edge)
        inference_size = (round(original_width * scale), round(original_height * scale))
        if min(inference_size) < self._min_face_size:
            return ()
        if scale < 1.0:
            inference_image = cv2.resize(
                image,
                inference_size,
                interpolation=cv2.INTER_AREA,
            )
        else:
            inference_image = image

        height, width = inference_image.shape[:2]
        self._detector.setInputSize((width, height))
        _, faces = self._detector.detect(inference_image)
        filtered_faces = [] if faces is None else self._filter_detections(faces)
        filtered_faces = self._add_low_light_detections(
            inference_image, filtered_faces
        )
        if not filtered_faces:
            filtered_faces = self._detect_rotated(inference_image)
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

    def _detect_rotated(self, image: object) -> list[object]:
        cv2, np = self._cv2, self._np
        height, width = image.shape[:2]
        for angle in ROTATION_RETRY_ANGLES:
            matrix = cv2.getRotationMatrix2D((width / 2, height / 2), angle, 1)
            cosine, sine = abs(matrix[0, 0]), abs(matrix[0, 1])
            rotated_width = round(width * cosine + height * sine)
            rotated_height = round(height * cosine + width * sine)
            matrix[:, 2] += ((rotated_width - width) / 2, (rotated_height - height) / 2)
            # Keep each retry within the same detector input budget.
            scale = min(1.0, self._max_edge / max(rotated_width, rotated_height))
            matrix *= scale
            size = (max(1, round(rotated_width * scale)), max(1, round(rotated_height * scale)))
            rotated = cv2.warpAffine(image, matrix, size)
            self._detector.setInputSize(size)
            _, faces = self._detector.detect(rotated)
            if faces is None:
                continue
            inverse = cv2.invertAffineTransform(matrix)
            recovered = []
            for face in self._filter_detections(faces):
                x, y, w, h = face[:4]
                corners = np.array([[x, y], [x + w, y], [x, y + h], [x + w, y + h]])
                points = np.vstack((corners, face[4:14].reshape(5, 2)))
                mapped = points @ inverse[:, :2].T + inverse[:, 2]
                if not ((mapped[4:] >= 0) & (mapped[4:] < (width, height))).all():
                    continue
                low = np.maximum(mapped[:4].min(axis=0), 0)
                high = np.minimum(mapped[:4].max(axis=0), (width, height))
                result = face.copy()
                result[:4] = (*low, *(high - low))
                result[4:14] = mapped[4:].reshape(-1)
                recovered.append(result)
            if recovered:
                return recovered
        return []

    def _add_low_light_detections(
        self, image: object, accepted: list[object]
    ) -> list[object]:
        """Add faces that only appear on a brightened copy of a dark image.

        Detections from the normal pass are kept unchanged. The brightened copy
        is used for detection only; embeddings still come from original pixels.
        """
        cv2, np = self._cv2, self._np
        if self._low_light_threshold is None:
            return accepted
        lighting = measure_lighting(cv2, np, image)
        if not lighting.low_light:
            return accepted
        median = max(lighting.median_luma, 1.0) / 255.0
        gamma = max(
            LOW_LIGHT_MIN_GAMMA,
            math.log(LOW_LIGHT_TARGET_MEDIAN) / math.log(median),
        )
        table = (255.0 * (np.arange(256) / 255.0) ** gamma).astype(np.uint8)
        self._detector.setScoreThreshold(self._low_light_threshold)
        try:
            _, faces = self._detector.detect(cv2.LUT(image, table))
        finally:
            self._detector.setScoreThreshold(self._detection_threshold)
        if faces is None:
            return accepted
        return accepted + [
            face
            for face in self._filter_detections(faces)
            if all(self._iou(face, prior) < 0.25 for prior in accepted)
        ]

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


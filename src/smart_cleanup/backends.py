from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from smart_cleanup.content import ContentEngine, ContentSignals
from smart_cleanup.faces import FaceEngine, FaceObservation
from smart_cleanup.image_io import decode_opencv_image
from smart_cleanup.lighting import LightingSignals, analyse_lighting, measure_lighting


@dataclass(frozen=True, slots=True)
class BackendCapabilities:
    backend_id: str
    label: str
    device: str
    available: bool
    supports_batching: bool
    reason: str = ""


class AnalysisBackend(Protocol):
    @property
    def capabilities(self) -> BackendCapabilities: ...

    @property
    def cache_key(self) -> str: ...

    @property
    def face_model_key(self) -> str: ...

    @property
    def content_model_key(self) -> str | None: ...

    def decode(self, image_path: str | Path) -> Any: ...

    def analyse_faces(
        self, image_path: str | Path, decoded_image: Any
    ) -> tuple[FaceObservation, ...]: ...

    def analyse_content(
        self, image_path: str | Path, decoded_image: Any
    ) -> ContentSignals | None: ...

    def analyse_lighting(
        self, image_path: str | Path, decoded_image: Any
    ) -> LightingSignals: ...


class OpenCvCpuBackend:
    """Reference backend that decodes once and runs every model locally on CPU."""

    def __init__(
        self,
        face_engine: FaceEngine,
        content_engine: ContentEngine | None = None,
        lighting_analyser: Callable[[Path], LightingSignals] = analyse_lighting,
    ) -> None:
        import cv2
        import numpy as np

        self._cv2 = cv2
        self._np = np
        self.face_engine = face_engine
        self.content_engine = content_engine
        self._lighting_analyser = lighting_analyser
        digest = hashlib.sha256(face_engine.model_key.encode())
        if content_engine is not None:
            digest.update(content_engine.model_key.encode())
        digest.update(b"backend=opencv-cpu-v1")
        self._cache_key = f"opencv-cpu:{digest.hexdigest()}"

    @property
    def capabilities(self) -> BackendCapabilities:
        return BackendCapabilities(
            backend_id="opencv-cpu",
            label="OpenCV CPU",
            device="cpu",
            available=True,
            supports_batching=False,
        )

    @property
    def cache_key(self) -> str:
        return self._cache_key

    @property
    def face_model_key(self) -> str:
        return self.face_engine.model_key

    @property
    def content_model_key(self) -> str | None:
        return None if self.content_engine is None else self.content_engine.model_key

    def decode(self, image_path: str | Path) -> Any:
        return decode_opencv_image(self._cv2, self._np, image_path)

    def analyse_faces(
        self, image_path: str | Path, decoded_image: Any
    ) -> tuple[FaceObservation, ...]:
        analyse_image = getattr(self.face_engine, "analyse_image", None)
        if callable(analyse_image):
            return analyse_image(decoded_image)
        return self.face_engine.analyse(image_path)

    def analyse_content(
        self, image_path: str | Path, decoded_image: Any
    ) -> ContentSignals | None:
        if self.content_engine is None:
            return None
        analyse_image = getattr(self.content_engine, "analyse_image", None)
        if callable(analyse_image):
            return analyse_image(decoded_image)
        return self.content_engine.analyse(image_path)

    def analyse_lighting(
        self, image_path: str | Path, decoded_image: Any
    ) -> LightingSignals:
        if self._lighting_analyser is analyse_lighting:
            return measure_lighting(self._cv2, self._np, decoded_image)
        return self._lighting_analyser(Path(image_path))


def available_backends() -> tuple[BackendCapabilities, ...]:
    """Report implemented local backends without claiming future GPU support."""
    try:
        import cv2  # noqa: F401
        import numpy  # noqa: F401
    except ImportError as error:
        cpu = BackendCapabilities(
            backend_id="opencv-cpu",
            label="OpenCV CPU",
            device="cpu",
            available=False,
            supports_batching=False,
            reason=str(error),
        )
    else:
        cpu = BackendCapabilities(
            backend_id="opencv-cpu",
            label="OpenCV CPU",
            device="cpu",
            available=True,
            supports_batching=False,
        )
    return (cpu,)

from __future__ import annotations

import hashlib
import platform
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, Protocol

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


ExecutionMode = Literal["automatic", "cpu", "gpu"]


@dataclass(frozen=True, slots=True)
class BatchPolicy:
    """Conservative bounds for future-capable GPU inference queues.

    The current YuNet/SFace OpenCV APIs accept one image at a time.  We still
    expose an explicit bound so callers never grow an unbounded GPU work queue.
    """

    max_batch_size: int
    max_in_flight: int
    vram_megabytes: int | None = None


class BackendUnavailableError(RuntimeError):
    pass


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
    def compatible_face_model_keys(self) -> tuple[str, ...]:
        keys = getattr(self.face_engine, "compatible_model_keys", None)
        if keys is None:
            return (self.face_model_key,)
        # The unversioned key includes protected examples from all OpenCV versions.
        return tuple(
            key for key in keys
            if not (";opencv=" in key and key.partition(";opencv=")[0] in keys)
        )

    @property
    def content_model_key(self) -> str | None:
        return None if self.content_engine is None else self.content_engine.model_key

    @property
    def lighting_cache_key(self) -> str | None:
        if self._lighting_analyser is analyse_lighting:
            return f"opencv-lighting-v1:{self._cv2.__version__}"
        return None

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


class OpenCvCudaBackend(OpenCvCpuBackend):
    """OpenCV DNN CUDA backend; construction is allowed only after probing."""

    def __init__(
        self, face_engine: FaceEngine, content_engine: ContentEngine | None = None
    ) -> None:
        super().__init__(face_engine, content_engine)
        self._cache_key = self._cache_key.replace("opencv-cpu:", "opencv-cuda:", 1)

    @property
    def capabilities(self) -> BackendCapabilities:
        return BackendCapabilities(
            backend_id="opencv-cuda",
            label="OpenCV CUDA",
            device="gpu",
            available=True,
            supports_batching=False,
            reason="YuNet and SFace currently process one image at a time.",
        )


class AutomaticFallbackBackend:
    """Retry a failed GPU operation on CPU and remain on CPU for the run."""

    def __init__(self, primary: AnalysisBackend, fallback: AnalysisBackend) -> None:
        self._active = primary
        self._fallback = fallback
        primary_key = getattr(primary, "lighting_cache_key", None)
        fallback_key = getattr(fallback, "lighting_cache_key", None)
        self.lighting_cache_key = primary_key if primary_key == fallback_key else None
        self.fallback_reason = ""
        self._face_model_key = "automatic:" + hashlib.sha256(
            f"{primary.face_model_key}|{fallback.face_model_key}".encode()
        ).hexdigest()
        if primary.content_model_key is None and fallback.content_model_key is None:
            self._content_model_key = None
        else:
            content_keys = f"{primary.content_model_key}|{fallback.content_model_key}"
            self._content_model_key = "automatic:" + hashlib.sha256(
                content_keys.encode()
            ).hexdigest()

    @property
    def capabilities(self) -> BackendCapabilities:
        return self._active.capabilities

    @property
    def cache_key(self) -> str:
        return self._active.cache_key

    @property
    def face_model_key(self) -> str:
        return self._face_model_key

    @property
    def compatible_face_model_keys(self) -> tuple[str, ...]:
        keys: list[str] = []
        for backend in (self._active, self._fallback):
            keys.extend(
                getattr(backend, "compatible_face_model_keys", (backend.face_model_key,))
            )
        return tuple(dict.fromkeys(keys))

    @property
    def content_model_key(self) -> str | None:
        return self._content_model_key

    @property
    def face_cache_key(self) -> str:
        return f"automatic:{self._active.capabilities.backend_id}:{self._active.face_model_key}"

    @property
    def content_cache_key(self) -> str | None:
        key = self._active.content_model_key
        return None if key is None else f"automatic:{self._active.capabilities.backend_id}:{key}"

    def _call(self, method: str, *args: Any) -> Any:
        try:
            return getattr(self._active, method)(*args)
        except Exception as error:
            if self._active is self._fallback:
                raise
            self.fallback_reason = f"GPU failed; continued on CPU: {error}"
            self._active = self._fallback
            return getattr(self._active, method)(*args)

    def decode(self, image_path: str | Path) -> Any:
        return self._active.decode(image_path)

    def analyse_faces(
        self, image_path: str | Path, decoded_image: Any
    ) -> tuple[FaceObservation, ...]:
        return self._call("analyse_faces", image_path, decoded_image)

    def analyse_content(
        self, image_path: str | Path, decoded_image: Any
    ) -> ContentSignals | None:
        return self._call("analyse_content", image_path, decoded_image)

    def analyse_lighting(
        self, image_path: str | Path, decoded_image: Any
    ) -> LightingSignals:
        return self._active.analyse_lighting(image_path, decoded_image)


def recommended_batch_policy(vram_megabytes: int | None) -> BatchPolicy:
    """Return deliberately small VRAM-aware queue bounds."""
    if vram_megabytes is None or vram_megabytes < 2_048:
        return BatchPolicy(
            max_batch_size=1, max_in_flight=2, vram_megabytes=vram_megabytes
        )
    if vram_megabytes < 4_096:
        return BatchPolicy(
            max_batch_size=2, max_in_flight=4, vram_megabytes=vram_megabytes
        )
    if vram_megabytes < 8_192:
        return BatchPolicy(
            max_batch_size=4, max_in_flight=8, vram_megabytes=vram_megabytes
        )
    return BatchPolicy(max_batch_size=8, max_in_flight=16, vram_megabytes=vram_megabytes)


def _opencv_build_has_cuda(build_information: str) -> bool:
    """Accept OpenCV's CUDA line with or without version details."""
    return any(
        line.strip().startswith("NVIDIA CUDA:")
        and line.split(":", 1)[1].strip().startswith("YES")
        for line in build_information.splitlines()
    )


def _cuda_capability() -> BackendCapabilities:
    try:
        import cv2
        build = cv2.getBuildInformation()
        built = _opencv_build_has_cuda(build)
        devices = cv2.cuda.getCudaEnabledDeviceCount() if hasattr(cv2, "cuda") else 0
    except Exception as error:
        return BackendCapabilities("opencv-cuda", "OpenCV CUDA", "gpu", False, False, str(error))
    if not built:
        return BackendCapabilities(
            "opencv-cuda", "OpenCV CUDA", "gpu", False, False,
            "This OpenCV package was built without CUDA support.",
        )
    if devices < 1:
        return BackendCapabilities(
            "opencv-cuda", "OpenCV CUDA", "gpu", False, False,
            "No CUDA-capable device with a working driver was found.",
        )
    return BackendCapabilities(
        "opencv-cuda", "OpenCV CUDA", "gpu", True, False,
        "YuNet and SFace currently process one image at a time.",
    )


def _directml_capability() -> BackendCapabilities:
    reason = (
        "DirectML is available only in Windows builds."
        if platform.system() != "Windows"
        else "The DirectML model adapter is not included in this release."
    )
    return BackendCapabilities("directml", "DirectML", "gpu", False, False, reason)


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
    return (cpu, _cuda_capability(), _directml_capability())


def select_backend(mode: ExecutionMode = "automatic") -> BackendCapabilities:
    """Resolve a user-facing mode without claiming unavailable acceleration."""
    capabilities = available_backends()
    cpu = next(item for item in capabilities if item.backend_id == "opencv-cpu")
    gpu = next((item for item in capabilities if item.device == "gpu" and item.available), None)
    if mode == "cpu":
        return cpu
    if mode == "gpu":
        if gpu is None:
            details = "; ".join(item.reason for item in capabilities if item.device == "gpu")
            raise BackendUnavailableError(f"No supported GPU backend is available. {details}")
        return gpu
    return gpu or cpu

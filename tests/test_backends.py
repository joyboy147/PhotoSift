from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from PIL import Image

from smart_cleanup.backends import (
    AutomaticFallbackBackend,
    BackendCapabilities,
    BackendUnavailableError,
    OpenCvCpuBackend,
    _opencv_build_has_cuda,
    available_backends,
    recommended_batch_policy,
    select_backend,
)
from smart_cleanup.content import ContentSignals
from smart_cleanup.faces import FaceObservation


class FakeFaceEngine:
    model_key = "fake-face-v1"

    def analyse(self, image_path: str | Path) -> tuple[FaceObservation, ...]:
        return (FaceObservation((1.0, 2.0, 3.0, 4.0), 0.9, (1.0, 0.0)),)


class FakeContentEngine:
    def __init__(self, model_key: str = "fake-content-v1") -> None:
        self.model_key = model_key

    def analyse(self, image_path: str | Path) -> ContentSignals:
        return ContentSignals(2, 0.1, 0.2, 0.9, True, False)


class BackendTests(unittest.TestCase):
    def test_cuda_build_parser_accepts_version_details(self) -> None:
        self.assertTrue(
            _opencv_build_has_cuda("NVIDIA CUDA: YES (ver 12.4, CUFFT CUBLAS)")
        )
        self.assertTrue(_opencv_build_has_cuda("NVIDIA CUDA: YES"))
        self.assertFalse(_opencv_build_has_cuda("NVIDIA CUDA: NO"))

    def test_cpu_backend_preserves_reference_engine_results(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "photo.png"
            Image.new("RGB", (20, 20), "white").save(path)
            face = FakeFaceEngine()
            content = FakeContentEngine()
            backend = OpenCvCpuBackend(face, content)
            decoded = backend.decode(path)

            self.assertEqual(backend.analyse_faces(path, decoded), face.analyse(path))
            self.assertEqual(
                backend.analyse_content(path, decoded), content.analyse(path)
            )
            self.assertEqual(backend.capabilities.device, "cpu")
            self.assertTrue(backend.capabilities.available)

    def test_backend_cache_key_includes_model_identity(self) -> None:
        first = OpenCvCpuBackend(FakeFaceEngine(), FakeContentEngine("content-a"))
        second = OpenCvCpuBackend(FakeFaceEngine(), FakeContentEngine("content-b"))

        self.assertNotEqual(first.cache_key, second.cache_key)
        self.assertEqual(first.face_model_key, FakeFaceEngine.model_key)
        self.assertEqual(first.content_model_key, "content-a")

    def test_capability_detection_reports_cpu_backend(self) -> None:
        capabilities = {item.backend_id: item for item in available_backends()}
        self.assertIn("opencv-cpu", capabilities)
        self.assertTrue(capabilities["opencv-cpu"].available)

    def test_cpu_mode_is_always_selectable(self) -> None:
        self.assertEqual(select_backend("cpu").backend_id, "opencv-cpu")

    def test_gpu_mode_never_silently_claims_cpu(self) -> None:
        gpu = [item for item in available_backends() if item.device == "gpu"]
        if any(item.available for item in gpu):
            self.assertEqual(select_backend("gpu").device, "gpu")
        else:
            with self.assertRaises(BackendUnavailableError):
                select_backend("gpu")

    def test_vram_policy_stays_bounded(self) -> None:
        self.assertEqual(recommended_batch_policy(None).max_batch_size, 1)
        self.assertEqual(recommended_batch_policy(3_000).max_batch_size, 2)
        self.assertEqual(recommended_batch_policy(6_000).max_batch_size, 4)
        self.assertEqual(recommended_batch_policy(12_000).max_batch_size, 8)

    def test_automatic_backend_falls_back_once(self) -> None:
        class FailingBackend(OpenCvCpuBackend):
            @property
            def capabilities(self) -> BackendCapabilities:
                return BackendCapabilities("test-gpu", "Test GPU", "gpu", True, False)

            def analyse_faces(self, image_path, decoded_image):
                raise RuntimeError("simulated device loss")

        primary = FailingBackend(FakeFaceEngine())
        fallback = OpenCvCpuBackend(FakeFaceEngine())
        backend = AutomaticFallbackBackend(primary, fallback)
        result = backend.analyse_faces(Path("unused"), object())

        self.assertEqual(result, FakeFaceEngine().analyse(Path("unused")))
        self.assertEqual(backend.capabilities.device, "cpu")
        self.assertIn("continued on CPU", backend.fallback_reason)


if __name__ == "__main__":
    unittest.main()

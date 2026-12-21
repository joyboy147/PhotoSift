from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from PIL import Image

from smart_cleanup.backends import OpenCvCpuBackend, available_backends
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


if __name__ == "__main__":
    unittest.main()

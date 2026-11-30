from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from smart_cleanup.image_io import decode_opencv_image


class ImageIoTests(unittest.TestCase):
    def test_decodes_image_from_non_ascii_path(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory) / "ಕುಟುಂಬ ಚಿತ್ರಗಳು"
            folder.mkdir()
            path = folder / "ಚಿತ್ರ.png"
            Image.new("RGB", (17, 19), "purple").save(path)

            decoded = decode_opencv_image(cv2, np, path)

            self.assertEqual(decoded.shape[:2], (19, 17))


if __name__ == "__main__":
    unittest.main()

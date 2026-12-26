from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

import cv2
import numpy as np

from PIL import Image, ImageDraw, ImageFont

from smart_cleanup.content import (
    ContentSignals,
    OpenCvTextGraphicEngine,
    classify_visual_type,
    plausible_text_layout,
)
from smart_cleanup.content_store import ContentCache
from smart_cleanup.paths import DEFAULT_TEXT_MODEL


class ContentTests(unittest.TestCase):
    def test_centered_quote_card_and_structured_page_stay_distinct(self) -> None:
        engine = OpenCvTextGraphicEngine.__new__(OpenCvTextGraphicEngine)
        engine._cv2 = cv2
        engine._np = np
        engine._input_size = 100
        engine._model = Mock()
        picture = np.full((100, 100, 3), 255, dtype=np.uint8)
        centered = np.array([
            [[25, y], [75, y], [75, y + 6], [25, y + 6]]
            for y in range(10, 80, 12)
        ])
        artwork = picture.copy()
        artwork[:40, :] = (160, 45, 20)
        dense_page = np.concatenate((centered, centered + [0, 3], centered + [0, 6]))
        for image, boxes, expected, document_risk in (
            (picture, centered, "forwarded_graphic", False),
            (picture, centered - [18, 0], "document_like", True),
            (artwork, centered - [18, 0], "forwarded_graphic", False),
            (artwork, dense_page, "document_like", True),
        ):
            engine._model.detect.return_value = (boxes, np.full(len(boxes), 0.98))
            signals = engine.analyse_image(image)
            self.assertEqual(classify_visual_type(signals), expected)
            self.assertEqual(signals.document_risk, document_risk)

    def test_single_large_text_candidate_is_uncertain(self) -> None:
        engine = OpenCvTextGraphicEngine.__new__(OpenCvTextGraphicEngine)
        engine._cv2 = cv2
        engine._np = np
        engine._input_size = 100
        engine._model = Mock()
        engine._model.detect.return_value = (
            np.array([[[5, 5], [75, 5], [75, 20], [5, 20]]]),
            np.array([0.98]),
        )
        signals = engine.analyse_image(np.full((100, 100, 3), 100, dtype=np.uint8))
        self.assertGreater(signals.text_area_ratio, 0.10)
        self.assertFalse(signals.likely_text_graphic)
        self.assertEqual(classify_visual_type(signals), "uncertain")

    def test_rejects_dense_cloud_of_tiny_false_text_regions(self) -> None:
        self.assertFalse(plausible_text_layout(53, 0.06))
        self.assertTrue(plausible_text_layout(8, 0.06))
        self.assertTrue(plausible_text_layout(40, 0.16))

    def test_visual_types_separate_minor_text_documents_and_forwarded_graphics(self) -> None:
        self.assertEqual(
            classify_visual_type(ContentSignals(1, 0.004, 0.0, 0.92, False, False)),
            "photo_like",
        )
        self.assertEqual(
            classify_visual_type(ContentSignals(6, 0.12, 0.8, 0.95, False, True)),
            "document_like",
        )
        self.assertEqual(
            classify_visual_type(ContentSignals(3, 0.09, 0.1, 0.96, True, False)),
            "forwarded_graphic",
        )
        self.assertEqual(
            classify_visual_type(ContentSignals(2, 0.018, 0.2, 0.65, False, False)),
            "uncertain",
        )
        self.assertEqual(classify_visual_type(None), "uncertain")

    def test_content_cache_round_trip(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            cache = ContentCache(Path(directory) / "state.sqlite3")
            signals = ContentSignals(4, 0.12, 0.1, 0.98, True, False)

            cache.save("hash", "model", signals)

            self.assertEqual(cache.load("hash", "model"), signals)
            self.assertIsNone(cache.load("hash", "different-model"))

    @unittest.skipUnless(DEFAULT_TEXT_MODEL.is_file(), "local PP-OCR model unavailable")
    def test_real_model_distinguishes_documents_forwards_and_minor_text(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            font_paths = (
                Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
                Path("C:/Windows/Fonts/arialbd.ttf"),
            )
            font_path = next((path for path in font_paths if path.is_file()), None)
            if font_path is None:
                self.skipTest("no supported bold test font is installed")
            font = ImageFont.truetype(str(font_path), 52)

            quote = Image.new("RGB", (900, 900), (30, 60, 110))
            quote_draw = ImageDraw.Draw(quote)
            for index, line in enumerate(
                ("LIFE IS SHORT", "MAKE IT COUNT", "BE KIND", "EVERY DAY")
            ):
                quote_draw.text((70, 130 + index * 150), line, font=font, fill="white")
            quote_path = root / "quote.png"
            quote.save(quote_path)

            document = Image.new("RGB", (900, 900), "white")
            document_draw = ImageDraw.Draw(document)
            for index, line in enumerate(
                ("Invoice 1029", "Customer Name", "Total 5000", "Payment received")
            ):
                document_draw.text((70, 130 + index * 150), line, font=font, fill="black")
            document_path = root / "document.png"
            document.save(document_path)

            document_cases: dict[str, tuple[object, tuple[str, ...]]] = {
                "notes": (
                    "white",
                    (
                        "PHYSICS NOTES",
                        "Velocity equals distance by time",
                        "Acceleration changes velocity",
                        "Remember the final formula",
                    ),
                ),
                "slide": (
                    (235, 240, 250),
                    (
                        "QUARTERLY RESULTS",
                        "Revenue increased this year",
                        "Customer growth remained strong",
                        "Next steps and priorities",
                    ),
                ),
                "whiteboard": (
                    (230, 235, 225),
                    (
                        "PROJECT PLAN",
                        "Research the problem",
                        "Build the prototype",
                        "Test with real users",
                        "Review the results",
                    ),
                ),
                "receipt": (
                    "white",
                    (
                        "CITY STORE",
                        "Item one 120.00",
                        "Item two 80.00",
                        "Tax 10.00",
                        "TOTAL 210.00",
                    ),
                ),
                "certificate": (
                    (250, 245, 225),
                    (
                        "CERTIFICATE OF ACHIEVEMENT",
                        "This certificate is presented to",
                        "ALEX MORGAN",
                        "For outstanding performance",
                    ),
                ),
            }
            generated_documents: list[Path] = []
            for name, (background, lines) in document_cases.items():
                image = Image.new("RGB", (900, 900), background)
                draw = ImageDraw.Draw(image)
                for index, line in enumerate(lines):
                    draw.text(
                        (55, 100 + index * 130), line, font=font, fill="black"
                    )
                path = root / f"{name}.png"
                image.save(path)
                generated_documents.append(path)

            timestamp_photo = Image.new("RGB", (900, 900), (70, 140, 70))
            timestamp_draw = ImageDraw.Draw(timestamp_photo)
            timestamp_draw.text(
                (680, 840),
                "21 DEC 2026",
                font=ImageFont.truetype(str(font_path), 16),
                fill="white",
            )
            timestamp_path = root / "timestamp-photo.png"
            timestamp_photo.save(timestamp_path)

            engine = OpenCvTextGraphicEngine(DEFAULT_TEXT_MODEL)
            quote_signals = engine.analyse(quote_path)
            document_signals = engine.analyse(document_path)

            self.assertTrue(quote_signals.likely_text_graphic)
            self.assertFalse(quote_signals.document_risk)
            self.assertTrue(document_signals.document_risk)
            self.assertFalse(document_signals.likely_text_graphic)
            self.assertEqual(classify_visual_type(quote_signals), "forwarded_graphic")
            self.assertEqual(classify_visual_type(document_signals), "document_like")
            for path in generated_documents:
                with self.subTest(path=path.name):
                    self.assertEqual(
                        classify_visual_type(engine.analyse(path)), "document_like"
                    )
            self.assertEqual(
                classify_visual_type(engine.analyse(timestamp_path)), "photo_like"
            )


if __name__ == "__main__":
    unittest.main()

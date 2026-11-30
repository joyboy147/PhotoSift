from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from smart_cleanup.content import ContentSignals, OpenCvTextGraphicEngine
from smart_cleanup.content_store import ContentCache
from smart_cleanup.paths import DEFAULT_TEXT_MODEL


class ContentTests(unittest.TestCase):
    def test_content_cache_round_trip(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            cache = ContentCache(Path(directory) / "state.sqlite3")
            signals = ContentSignals(4, 0.12, 0.1, 0.98, True, False)

            cache.save("hash", "model", signals)

            self.assertEqual(cache.load("hash", "model"), signals)
            self.assertIsNone(cache.load("hash", "different-model"))

    @unittest.skipUnless(DEFAULT_TEXT_MODEL.is_file(), "local PP-OCR model unavailable")
    def test_real_model_distinguishes_coloured_quote_from_white_document(self) -> None:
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

            engine = OpenCvTextGraphicEngine(DEFAULT_TEXT_MODEL)
            quote_signals = engine.analyse(quote_path)
            document_signals = engine.analyse(document_path)

            self.assertTrue(quote_signals.likely_text_graphic)
            self.assertFalse(quote_signals.document_risk)
            self.assertTrue(document_signals.document_risk)
            self.assertFalse(document_signals.likely_text_graphic)


if __name__ == "__main__":
    unittest.main()

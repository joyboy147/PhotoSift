from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from PIL import Image

from smart_cleanup.benchmark import benchmark_scan


class BenchmarkTests(unittest.TestCase):
    def test_empty_folder_has_no_misleading_projection(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            result = benchmark_scan(directory, workers=1, iterations=1)

        self.assertIsNone(result.projected_10k_seconds)
        self.assertIsNone(result.projected_100k_seconds)

    def test_benchmark_reports_throughput_and_peak_memory(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for index in range(3):
                Image.new("RGB", (12, 12), (index, 0, 0)).save(
                    root / f"image-{index}.png"
                )

            result = benchmark_scan(root, workers=2, iterations=2)

            self.assertEqual(len(result.runs), 2)
            self.assertTrue(all(run.images == 3 for run in result.runs))
            self.assertGreater(result.median_images_per_second, 0)
            self.assertGreater(result.peak_memory_bytes, 0)
            self.assertEqual(result.as_dict()["workers"], 2)
            self.assertIsNotNone(result.projected_10k_seconds)
            self.assertIsNotNone(result.projected_100k_seconds)
            assert result.projected_10k_seconds is not None
            assert result.projected_100k_seconds is not None
            self.assertGreater(result.projected_10k_seconds, 0)
            self.assertGreater(result.projected_100k_seconds, result.projected_10k_seconds)
            self.assertLessEqual(
                result.slowest_images_per_second,
                result.fastest_images_per_second,
            )


if __name__ == "__main__":
    unittest.main()

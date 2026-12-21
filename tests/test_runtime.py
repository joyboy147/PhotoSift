from __future__ import annotations

import unittest
from unittest.mock import patch

from smart_cleanup.runtime import recommended_profile


class RuntimeTests(unittest.TestCase):
    def test_runtime_profile_is_bounded_for_midrange_hardware(self) -> None:
        profile = recommended_profile()

        self.assertIn(profile.execution_device, {"cpu", "gpu"})
        self.assertGreaterEqual(profile.inference_workers, 1)
        self.assertLessEqual(profile.inference_workers, 4)
        self.assertGreaterEqual(profile.scan_workers, 1)
        self.assertLessEqual(profile.scan_workers, 8)
        self.assertGreaterEqual(profile.max_in_flight_files, profile.scan_workers)
        self.assertEqual(profile.max_inference_edge, 1280)
        self.assertIn("opencv-cpu", profile.available_backends)
        self.assertIn(profile.memory_tier, {"low", "constrained", "normal"})

    def test_low_memory_profile_uses_one_bounded_worker(self) -> None:
        with (
            patch("smart_cleanup.runtime.os.cpu_count", return_value=16),
            patch(
                "smart_cleanup.runtime._available_memory_bytes",
                return_value=1024**3,
            ),
        ):
            profile = recommended_profile()

        self.assertEqual(profile.memory_tier, "low")
        self.assertEqual(profile.scan_workers, 1)
        self.assertEqual(profile.inference_workers, 1)
        self.assertEqual(profile.max_in_flight_files, 2)


if __name__ == "__main__":
    unittest.main()

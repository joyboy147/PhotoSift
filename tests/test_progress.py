from __future__ import annotations

import threading
import time
import unittest

from smart_cleanup.progress import (
    PauseController,
    ProgressEstimator,
    ProgressUpdate,
    format_duration,
)


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


class ProgressTests(unittest.TestCase):
    def test_eta_waits_for_enough_samples_and_resets_between_stages(self) -> None:
        clock = FakeClock()
        estimator = ProgressEstimator(
            clock=clock,
            smoothing=0.5,
            minimum_samples=3,
            minimum_elapsed=0.0,
            minimum_fraction=0.0,
        )

        self.assertIsNone(
            estimator.add_eta(ProgressUpdate("Analyzing", 0, 10)).eta_seconds
        )
        for completed in (1, 2):
            clock.now += 1.0
            self.assertIsNone(
                estimator.add_eta(
                    ProgressUpdate("Analyzing", completed, 10)
                ).eta_seconds
            )
        clock.now += 1.0
        update = estimator.add_eta(ProgressUpdate("Analyzing", 3, 10))
        self.assertEqual(update.eta_seconds, 7.0)

        clock.now += 1.0
        reset = estimator.add_eta(ProgressUpdate("Saving", 0, 1))
        self.assertIsNone(reset.eta_seconds)

    def test_unknown_or_complete_work_has_no_eta(self) -> None:
        clock = FakeClock()
        estimator = ProgressEstimator(
            clock=clock, minimum_samples=1, minimum_elapsed=0.0
        )
        estimator.add_eta(ProgressUpdate("Scanning", 0, None))
        clock.now = 1.0
        self.assertIsNone(
            estimator.add_eta(ProgressUpdate("Scanning", 1, None)).eta_seconds
        )
        clock.now = 2.0
        self.assertIsNone(
            estimator.add_eta(ProgressUpdate("Scanning", 2, 2)).eta_seconds
        )

    def test_formats_estimated_durations(self) -> None:
        self.assertEqual(format_duration(None), "Calculating...")
        self.assertEqual(format_duration(14.4), "approximately 14 sec")
        self.assertEqual(format_duration(125), "approximately 2 min 05 sec")
        self.assertEqual(format_duration(3720), "approximately 1 hr 02 min")

    def test_large_job_withholds_eta_until_meaningful_progress(self) -> None:
        clock = FakeClock()
        estimator = ProgressEstimator(
            clock=clock,
            minimum_samples=2,
            minimum_elapsed=5.0,
            minimum_fraction=0.05,
        )
        estimator.add_eta(ProgressUpdate("Analyzing", 0, 8_000))
        for completed in (100, 200, 300):
            clock.now += 2.0
            update = estimator.add_eta(
                ProgressUpdate("Analyzing", completed, 8_000)
            )
            self.assertIsNone(update.eta_seconds)
        clock.now += 2.0
        update = estimator.add_eta(ProgressUpdate("Analyzing", 400, 8_000))
        self.assertIsNotNone(update.eta_seconds)

    def test_copy_eta_uses_bytes_instead_of_uneven_file_count(self) -> None:
        clock = FakeClock()
        estimator = ProgressEstimator(
            clock=clock,
            minimum_samples=1,
            minimum_elapsed=0.0,
            minimum_fraction=0.0,
        )
        estimator.add_eta(
            ProgressUpdate("Copying", 0, 10, processed_bytes=0, total_bytes=1_000)
        )
        clock.now = 1.0
        update = estimator.add_eta(
            ProgressUpdate("Copying", 1, 10, processed_bytes=100, total_bytes=1_000)
        )
        self.assertEqual(update.eta_seconds, 9.0)

    def test_pause_controller_blocks_until_resumed(self) -> None:
        controller = PauseController()
        controller.pause()
        completed = threading.Event()

        def wait() -> None:
            controller.wait_if_paused()
            completed.set()

        worker = threading.Thread(target=wait)
        worker.start()
        time.sleep(0.03)
        self.assertFalse(completed.is_set())
        controller.resume()
        worker.join(timeout=1.0)
        self.assertTrue(completed.is_set())


if __name__ == "__main__":
    unittest.main()

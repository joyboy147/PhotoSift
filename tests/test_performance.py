from __future__ import annotations

import unittest

from smart_cleanup.performance import PerformanceRecorder


class FakeClock:
    def __init__(self) -> None:
        self.value = 0.0

    def __call__(self) -> float:
        return self.value


class PerformanceTests(unittest.TestCase):
    def test_records_stage_timings_and_throughput(self) -> None:
        clock = FakeClock()
        recorder = PerformanceRecorder(clock=clock)
        with recorder.stage("scan", items=20, bytes_processed=1000):
            clock.value = 4.0
        recorder.record("save", 1.0, items=20)

        report = recorder.report()

        self.assertEqual(report.total_seconds, 5.0)
        self.assertEqual(report.stages[0].items_per_second, 5.0)
        self.assertEqual(report.as_dict()["stages"][0]["name"], "scan")


if __name__ == "__main__":
    unittest.main()

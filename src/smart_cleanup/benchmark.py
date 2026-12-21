from __future__ import annotations

import statistics
import time
import tracemalloc
from dataclasses import asdict, dataclass
from pathlib import Path

from smart_cleanup.scanner import scan_folder


@dataclass(frozen=True, slots=True)
class BenchmarkRun:
    seconds: float
    images: int
    failures: int
    bytes_processed: int
    images_per_second: float


@dataclass(frozen=True, slots=True)
class BenchmarkResult:
    folder: Path
    workers: int
    max_in_flight: int
    runs: tuple[BenchmarkRun, ...]
    median_seconds: float
    median_images_per_second: float
    peak_memory_bytes: int

    def as_dict(self) -> dict[str, object]:
        return {
            "folder": str(self.folder),
            "workers": self.workers,
            "max_in_flight": self.max_in_flight,
            "runs": [asdict(run) for run in self.runs],
            "median_seconds": self.median_seconds,
            "median_images_per_second": self.median_images_per_second,
            "peak_memory_bytes": self.peak_memory_bytes,
        }


def benchmark_scan(
    folder: str | Path,
    *,
    workers: int,
    max_in_flight: int | None = None,
    iterations: int = 3,
) -> BenchmarkResult:
    if iterations < 1:
        raise ValueError("benchmark iterations must be at least 1")
    limit = workers * 2 if max_in_flight is None else max_in_flight
    root = Path(folder).expanduser().resolve()
    runs: list[BenchmarkRun] = []
    tracemalloc.start()
    try:
        for _ in range(iterations):
            started = time.perf_counter()
            result = scan_folder(
                root,
                workers=workers,
                max_in_flight=limit,
            )
            elapsed = max(time.perf_counter() - started, 1e-9)
            image_count = len(result.images)
            runs.append(
                BenchmarkRun(
                    seconds=elapsed,
                    images=image_count,
                    failures=len(result.failures),
                    bytes_processed=sum(item.size_bytes for item in result.images),
                    images_per_second=image_count / elapsed,
                )
            )
        _, peak_memory = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    return BenchmarkResult(
        folder=root,
        workers=workers,
        max_in_flight=limit,
        runs=tuple(runs),
        median_seconds=statistics.median(run.seconds for run in runs),
        median_images_per_second=statistics.median(
            run.images_per_second for run in runs
        ),
        peak_memory_bytes=peak_memory,
    )

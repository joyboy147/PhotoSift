from __future__ import annotations

import statistics
import platform
import sys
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
    slowest_images_per_second: float
    fastest_images_per_second: float
    projected_10k_seconds: float | None
    projected_100k_seconds: float | None
    platform: str
    python_version: str

    def as_dict(self) -> dict[str, object]:
        return {
            "folder": str(self.folder),
            "workers": self.workers,
            "max_in_flight": self.max_in_flight,
            "runs": [asdict(run) for run in self.runs],
            "median_seconds": self.median_seconds,
            "median_images_per_second": self.median_images_per_second,
            "peak_memory_bytes": self.peak_memory_bytes,
            "observed_images_per_second": {
                "slowest": self.slowest_images_per_second,
                "median": self.median_images_per_second,
                "fastest": self.fastest_images_per_second,
            },
            "scan_only_projections_seconds": {
                "10000_images": self.projected_10k_seconds,
                "100000_images": self.projected_100k_seconds,
            },
            "platform": self.platform,
            "python_version": self.python_version,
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
    median_rate = statistics.median(run.images_per_second for run in runs)
    return BenchmarkResult(
        folder=root,
        workers=workers,
        max_in_flight=limit,
        runs=tuple(runs),
        median_seconds=statistics.median(run.seconds for run in runs),
        median_images_per_second=median_rate,
        peak_memory_bytes=peak_memory,
        slowest_images_per_second=min(run.images_per_second for run in runs),
        fastest_images_per_second=max(run.images_per_second for run in runs),
        projected_10k_seconds=None if median_rate <= 0 else 10_000 / median_rate,
        projected_100k_seconds=None if median_rate <= 0 else 100_000 / median_rate,
        platform=platform.platform(),
        python_version=sys.version.split()[0],
    )

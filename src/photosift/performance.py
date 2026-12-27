from __future__ import annotations

import time
import tracemalloc
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass


@dataclass(frozen=True, slots=True)
class StageMeasurement:
    name: str
    seconds: float
    items: int = 0
    bytes_processed: int = 0

    @property
    def items_per_second(self) -> float | None:
        return None if self.seconds <= 0 or self.items <= 0 else self.items / self.seconds

    def as_dict(self) -> dict[str, str | int | float | None]:
        data = asdict(self)
        data["items_per_second"] = self.items_per_second
        return data


@dataclass(frozen=True, slots=True)
class PerformanceReport:
    stages: tuple[StageMeasurement, ...]
    peak_memory_bytes: int = 0

    @property
    def total_seconds(self) -> float:
        return sum(stage.seconds for stage in self.stages)

    def as_dict(self) -> dict[str, object]:
        return {
            "total_seconds": self.total_seconds,
            "peak_memory_bytes": self.peak_memory_bytes,
            "stages": [stage.as_dict() for stage in self.stages],
        }


class PerformanceRecorder:
    """Local-only stage timing with optional peak Python-memory measurement."""

    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.perf_counter,
        measure_memory: bool = False,
    ) -> None:
        self._clock = clock
        self._measure_memory = measure_memory
        self._stages: list[StageMeasurement] = []
        self._started_tracing = False
        if measure_memory and not tracemalloc.is_tracing():
            tracemalloc.start()
            self._started_tracing = True

    @contextmanager
    def stage(
        self,
        name: str,
        *,
        items: int = 0,
        bytes_processed: int = 0,
    ) -> Iterator[None]:
        started = self._clock()
        try:
            yield
        finally:
            self._stages.append(
                StageMeasurement(
                    name=name,
                    seconds=max(0.0, self._clock() - started),
                    items=items,
                    bytes_processed=bytes_processed,
                )
            )

    def record(
        self,
        name: str,
        seconds: float,
        *,
        items: int = 0,
        bytes_processed: int = 0,
    ) -> None:
        self._stages.append(
            StageMeasurement(
                name=name,
                seconds=max(0.0, seconds),
                items=items,
                bytes_processed=bytes_processed,
            )
        )

    def report(self) -> PerformanceReport:
        peak = 0
        if self._measure_memory and tracemalloc.is_tracing():
            _, peak = tracemalloc.get_traced_memory()
            if self._started_tracing:
                tracemalloc.stop()
                self._started_tracing = False
        return PerformanceReport(tuple(self._stages), peak)

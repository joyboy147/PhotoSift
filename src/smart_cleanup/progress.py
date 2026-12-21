from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, replace


@dataclass(frozen=True, slots=True)
class ProgressUpdate:
    """Thread-safe snapshot of a long-running local operation."""

    stage: str
    completed: int = 0
    total: int | None = None
    processed_bytes: int = 0
    total_bytes: int | None = None
    succeeded: int = 0
    skipped: int = 0
    failed: int = 0
    detail: str = ""
    eta_seconds: float | None = None


ProgressCallback = Callable[[ProgressUpdate], None]


class OperationCancelled(RuntimeError):
    """Raised when a user cancels work at a safe operation boundary."""


class ProgressEstimator:
    """Add a stable ETA to progress snapshots without overstating precision."""

    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.monotonic,
        smoothing: float = 0.25,
        minimum_samples: int = 3,
        minimum_elapsed: float = 1.0,
    ) -> None:
        if not 0.0 < smoothing <= 1.0:
            raise ValueError("smoothing must be between 0 and 1")
        self._clock = clock
        self._smoothing = smoothing
        self._minimum_samples = minimum_samples
        self._minimum_elapsed = minimum_elapsed
        self._stage = ""
        self._started_at = 0.0
        self._last_at = 0.0
        self._last_completed = 0
        self._rate: float | None = None
        self._samples = 0

    def add_eta(self, update: ProgressUpdate) -> ProgressUpdate:
        now = self._clock()
        if update.stage != self._stage or update.completed < self._last_completed:
            self._stage = update.stage
            self._started_at = now
            self._last_at = now
            self._last_completed = update.completed
            self._rate = None
            self._samples = 0
            return replace(update, eta_seconds=None)

        elapsed = now - self._last_at
        completed_delta = update.completed - self._last_completed
        if elapsed > 0 and completed_delta > 0:
            instant_rate = completed_delta / elapsed
            if self._rate is None:
                self._rate = instant_rate
            else:
                alpha = self._smoothing
                self._rate = alpha * instant_rate + (1.0 - alpha) * self._rate
            self._samples += 1

        self._last_at = now
        self._last_completed = update.completed
        total = update.total
        enough_history = (
            self._samples >= self._minimum_samples
            and now - self._started_at >= self._minimum_elapsed
        )
        if (
            total is None
            or update.completed >= total
            or not enough_history
            or self._rate is None
            or self._rate <= 0
        ):
            return replace(update, eta_seconds=None)
        return replace(
            update,
            eta_seconds=max(0.0, (total - update.completed) / self._rate),
        )


def format_duration(seconds: float | None) -> str:
    if seconds is None:
        return "Calculating…"
    rounded = max(0, round(seconds))
    if rounded < 60:
        return f"about {rounded} sec"
    minutes, remaining = divmod(rounded, 60)
    if minutes < 60:
        return f"about {minutes} min {remaining:02d} sec"
    hours, minutes = divmod(minutes, 60)
    return f"about {hours} hr {minutes:02d} min"

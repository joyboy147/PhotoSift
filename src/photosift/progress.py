from __future__ import annotations

import threading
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


class PauseController:
    """Cooperative pause gate checked only at safe operation boundaries."""

    def __init__(self) -> None:
        self._condition = threading.Condition()
        self._paused = False

    @property
    def paused(self) -> bool:
        with self._condition:
            return self._paused

    def pause(self) -> None:
        with self._condition:
            self._paused = True

    def resume(self) -> None:
        with self._condition:
            self._paused = False
            self._condition.notify_all()

    def wait_if_paused(
        self, cancel_event: threading.Event | None = None
    ) -> None:
        with self._condition:
            while self._paused:
                if cancel_event is not None and cancel_event.is_set():
                    raise OperationCancelled("Operation cancelled while paused.")
                self._condition.wait(timeout=0.1)


class ProgressEstimator:
    """Add a stable ETA to progress snapshots without overstating precision."""

    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.monotonic,
        smoothing: float = 0.25,
        minimum_samples: int = 5,
        minimum_elapsed: float = 12.0,
        minimum_fraction: float = 0.08,
    ) -> None:
        if not 0.0 < smoothing <= 1.0:
            raise ValueError("smoothing must be between 0 and 1")
        if not 0.0 <= minimum_fraction < 1.0:
            raise ValueError("minimum_fraction must be between 0 and 1")
        self._clock = clock
        self._smoothing = smoothing
        self._minimum_samples = minimum_samples
        self._minimum_elapsed = minimum_elapsed
        self._minimum_fraction = minimum_fraction
        self._stage = ""
        self._started_at = 0.0
        self._last_at = 0.0
        self._last_completed = 0
        self._rate: float | None = None
        self._samples = 0

    def add_eta(self, update: ProgressUpdate) -> ProgressUpdate:
        now = self._clock()
        stage_name = update.stage.casefold()
        byte_weighted_stage = any(
            word in stage_name
            for word in ("scanning", "hashing", "organizing", "copying", "moving")
        )
        use_bytes = bool(
            byte_weighted_stage and update.total_bytes and update.total_bytes > 0
        )
        completed = update.processed_bytes if use_bytes else update.completed
        total = update.total_bytes if use_bytes else update.total
        if update.stage != self._stage or completed < self._last_completed:
            self._stage = update.stage
            self._started_at = now
            self._last_at = now
            self._last_completed = completed
            self._rate = None
            self._samples = 0
            return replace(update, eta_seconds=None)

        elapsed = now - self._last_at
        completed_delta = completed - self._last_completed
        if elapsed > 0 and completed_delta > 0:
            instant_rate = completed_delta / elapsed
            if self._rate is None:
                self._rate = instant_rate
            else:
                alpha = self._smoothing
                self._rate = alpha * instant_rate + (1.0 - alpha) * self._rate
            self._samples += 1

        self._last_at = now
        self._last_completed = completed
        fraction = 0.0 if not total else completed / total
        enough_history = (
            self._samples >= self._minimum_samples
            and now - self._started_at >= self._minimum_elapsed
            and fraction >= self._minimum_fraction
        )
        if (
            total is None
            or completed >= total
            or not enough_history
            or self._rate is None
            or self._rate <= 0
        ):
            return replace(update, eta_seconds=None)
        # Blend the recent moving rate with the whole-stage average. Mixed
        # photo collections contain cached, tiny, and expensive images; using
        # only the latest few files makes the displayed ETA jump wildly.
        overall_elapsed = now - self._started_at
        overall_rate = completed / overall_elapsed if overall_elapsed > 0 else 0.0
        stable_rate = (
            0.35 * self._rate + 0.65 * overall_rate
            if overall_rate > 0
            else self._rate
        )
        return replace(
            update,
            eta_seconds=max(0.0, (total - completed) / stable_rate),
        )


def format_duration(seconds: float | None) -> str:
    if seconds is None:
        return "Calculating..."
    rounded = max(0, round(seconds))
    if rounded < 60:
        return f"approximately {rounded} sec"
    minutes, remaining = divmod(rounded, 60)
    if minutes < 60:
        return f"approximately {minutes} min {remaining:02d} sec"
    hours, minutes = divmod(minutes, 60)
    return f"approximately {hours} hr {minutes:02d} min"

"""CPU-only lighting quality signal. See docs/low-light.md for the measurements."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from smart_cleanup.image_io import decode_opencv_image


# Luma values are 0-255 and are measured on a copy no larger than SAMPLE_EDGE.
SAMPLE_EDGE = 256
LOW_LIGHT_MEDIAN_LUMA = 60
SHADOW_LUMA = 60
HIGHLIGHT_LUMA = 220
BACKLIT_SHADOW_RATIO = 0.30
BACKLIT_HIGHLIGHT_RATIO = 0.25


@dataclass(frozen=True, slots=True)
class LightingSignals:
    median_luma: float
    shadow_ratio: float
    highlight_ratio: float

    @property
    def low_light(self) -> bool:
        return self.median_luma <= LOW_LIGHT_MEDIAN_LUMA

    @property
    def backlit(self) -> bool:
        return (
            not self.low_light
            and self.shadow_ratio >= BACKLIT_SHADOW_RATIO
            and self.highlight_ratio >= BACKLIT_HIGHLIGHT_RATIO
        )


def measure_lighting(cv2: Any, np: Any, image: Any) -> LightingSignals:
    """Measure a decoded BGR image without modifying it."""
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    scale = min(1.0, SAMPLE_EDGE / max(gray.shape))
    if scale < 1.0:
        size = (
            max(1, round(gray.shape[1] * scale)),
            max(1, round(gray.shape[0] * scale)),
        )
        gray = cv2.resize(gray, size, interpolation=cv2.INTER_AREA)
    return LightingSignals(
        median_luma=float(np.median(gray)),
        shadow_ratio=float(np.mean(gray <= SHADOW_LUMA)),
        highlight_ratio=float(np.mean(gray >= HIGHLIGHT_LUMA)),
    )


def analyse_lighting(image_path: str | Path) -> LightingSignals:
    import cv2
    import numpy as np

    return measure_lighting(cv2, np, decode_opencv_image(cv2, np, image_path))

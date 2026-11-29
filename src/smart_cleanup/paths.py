from __future__ import annotations

from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[2]
MODEL_DIRECTORY = PROJECT_ROOT / "models"
DEFAULT_DETECTOR_MODEL = MODEL_DIRECTORY / "face_detection_yunet_2023mar.onnx"
DEFAULT_RECOGNIZER_MODEL = MODEL_DIRECTORY / "face_recognition_sface_2021dec.onnx"
DEFAULT_TEXT_MODEL = MODEL_DIRECTORY / "text_detection_en_ppocrv3_2023may.onnx"


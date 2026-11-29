# Local face models

ONNX binaries in this directory are runtime assets and are intentionally ignored
by Git. The development configuration uses models published by the official
OpenCV Model Zoo:

- `face_detection_yunet_2023mar.onnx`
- `face_recognition_sface_2021dec.onnx`

The application must keep model selection configurable. Before distributing a
commercial build, review each model's license, training-data provenance, and
redistribution conditions independently of the application source license.


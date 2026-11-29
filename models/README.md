# Local face models

ONNX binaries in this directory are runtime assets and are intentionally ignored
by Git. The development configuration uses models published by the official
OpenCV Model Zoo:

- `face_detection_yunet_2023mar.onnx`
- `face_recognition_sface_2021dec.onnx`
- `text_detection_en_ppocrv3_2023may.onnx`

The locally tested PP-OCR model has SHA-256:

```text
03f550c6b406fda8bf54bd8327815f6c7e2edd98cea02348c93d879254366587
```

The application must keep model selection configurable. Before distributing a
commercial build, review each model's license, training-data provenance, and
redistribution conditions independently of the application source license.


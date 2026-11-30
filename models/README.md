# Local inference models

ONNX binaries in this directory are runtime assets and are intentionally ignored
by Git. The development configuration uses models published by the official
OpenCV Model Zoo:

- [`face_detection_yunet_2023mar.onnx`](https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx)
- [`face_recognition_sface_2021dec.onnx`](https://github.com/opencv/opencv_zoo/raw/main/models/face_recognition_sface/face_recognition_sface_2021dec.onnx)
- [`text_detection_en_ppocrv3_2023may.onnx`](https://github.com/opencv/opencv_zoo/raw/main/models/text_detection_ppocr/text_detection_en_ppocrv3_2023may.onnx)

Download all three and place them directly in this directory. See the main
[`README.md`](../README.md#3-download-the-local-ai-models) for Linux and Windows
commands, the expected directory layout, checksums, and troubleshooting.

The locally tested SHA-256 checksums are:

```text
8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4  face_detection_yunet_2023mar.onnx
0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79  face_recognition_sface_2021dec.onnx
03f550c6b406fda8bf54bd8327815f6c7e2edd98cea02348c93d879254366587  text_detection_en_ppocrv3_2023may.onnx
```

The application must keep model selection configurable. Before distributing a
commercial build, review each model's license, training-data provenance, and
redistribution conditions independently of the application source license.


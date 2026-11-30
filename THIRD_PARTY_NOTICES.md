# PhotoSift third-party model notices

PhotoSift distributions may bundle the following unmodified ONNX model files.
They are downloaded from the official OpenCV Zoo and verified by SHA-256 before
the release is built. These notices do not change PhotoSift's own licence.

## YuNet face detector

- File: `face_detection_yunet_2023mar.onnx`
- SHA-256: `8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4`
- Source: <https://github.com/opencv/opencv_zoo/tree/main/models/face_detection_yunet>
- Licence: MIT
- Copyright: Copyright (c) 2020 Shiqi Yu
- Included licence: `licenses/YUNET-MIT.txt`

## SFace face recognizer

- File: `face_recognition_sface_2021dec.onnx`
- SHA-256: `0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79`
- Source: <https://github.com/opencv/opencv_zoo/tree/main/models/face_recognition_sface>
- Licence declared by the model directory: Apache License 2.0
- Included licence: `licenses/SFACE-APACHE-2.0.txt`

The OpenCV Zoo model documentation identifies SFace contributors and the
Apache-2.0 licence, but does not currently identify the exact training dataset
for this checkpoint. Projects requiring formal commercial training-data
provenance should obtain their own legal review or upstream clarification.

## PP-OCRv3 English text detector

- File: `text_detection_en_ppocrv3_2023may.onnx`
- SHA-256: `03f550c6b406fda8bf54bd8327815f6c7e2edd98cea02348c93d879254366587`
- Source: <https://github.com/opencv/opencv_zoo/tree/main/models/text_detection_ppocr>
- Licence: Apache License 2.0
- Copyright: Copyright (c) 2016 PaddlePaddle Authors. All Rights Reserved
- Included licence: `licenses/PPOCR-APACHE-2.0.txt`

## No endorsement or warranty

The names OpenCV, OpenCV Zoo, YuNet, SFace, PaddlePaddle, and PP-OCR are used
only to identify the origins of the bundled components. Their licences do not
grant endorsement of PhotoSift. The components are provided under the warranty
disclaimers and liability limitations in their respective licence files.

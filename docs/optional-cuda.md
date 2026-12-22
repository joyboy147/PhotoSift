# Optional NVIDIA CUDA acceleration

PhotoSift does **not** require CUDA. The official Windows and Linux packages are
CPU-first, work without an NVIDIA GPU, and are the recommended choice for most
users. CPU mode remains the correctness reference and receives the same privacy,
classification, and deletion-safety protections as every other mode.

## What CUDA can and cannot accelerate

The optional OpenCV CUDA backend can accelerate YuNet face detection, SFace
embeddings, and PP-OCR text detection. Folder traversal, image reads, SHA-256
hashing, SQLite work, previews, copying, moving, and recycle-bin operations still
depend mainly on the CPU and storage device. A GPU therefore does not guarantee
that the complete cleanup run will become proportionally faster.

## Cost and availability

PhotoSift does not download CUDA automatically and does not bundle the CUDA
toolkit or cuDNN. Preparing a CUDA build may require several gigabytes for the
toolkit, development libraries, compiler, OpenCV sources, and temporary build
files. The current helper is intended for Linux developers with an NVIDIA GPU;
it is not a one-click dependency for ordinary users or the official Windows
release.

The tested development configuration is:

- NVIDIA GeForce RTX 4050 Laptop GPU (`sm_89`)
- CUDA 12.4 and cuDNN 9
- GCC/G++ 13, CMake, and Ninja
- OpenCV 5.1.0 built locally with CUDA DNN support

Other NVIDIA architectures require an appropriate `CUDA_ARCH_BIN` value and
their own testing. Driver/toolkit compatibility remains the user's or packager's
responsibility.

## Building the optional backend on Linux

First create the normal project environment and install the model files. After
the required NVIDIA development tools are already present, run:

```bash
scripts/build_opencv_cuda.sh
.venv/bin/photosift doctor
```

The helper builds under the ignored `build/opencv-cuda` directory and installs
the custom OpenCV runtime only into PhotoSift's `.venv`. It does not alter the
standard dependency lock or turn official release archives into CUDA packages.

In PhotoSift, **Automatic** uses CUDA when the compatible backend and device are
available and falls back to CPU if inference fails. Selecting **GPU** explicitly
reports an error instead of pretending acceleration is active when the runtime
is unavailable.

## Returning to the normal CPU runtime

Reinstall the locked PyPI OpenCV package:

```bash
uv sync --reinstall-package opencv-python-headless
.venv/bin/photosift doctor
```

The diagnostic output should list `opencv-cpu` as available. The normal CPU
release needs no CUDA toolkit, cuDNN, or custom compiler setup.

## Packaging policy

The official release workflow remains CPU-first. A future prebuilt GPU edition
must be a separate, clearly labelled artifact and must include platform testing,
GPU/CPU classification-parity checks, third-party licence review, driver and
architecture documentation, fallback verification, and an honest download-size
statement. Until then, do not advertise the normal archive as CUDA-enabled.

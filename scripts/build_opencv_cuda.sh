#!/usr/bin/env bash
set -euo pipefail

project_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
venv="${project_root}/.venv"
python="${venv}/bin/python"
opencv_version="5.1.0"
cuda_arch="8.9"
work_root="${PHOTOSIFT_CUDA_BUILD_DIR:-${project_root}/build/opencv-cuda}"
source_dir="${work_root}/opencv"
contrib_dir="${work_root}/opencv_contrib"
build_dir="${work_root}/build"
site_packages="$("${python}" -c 'import sysconfig; print(sysconfig.get_paths()["purelib"])')"
numpy_include="$("${python}" -c 'import numpy; print(numpy.get_include())')"
python_include="$("${python}" -c 'import sysconfig; print(sysconfig.get_paths()["include"])')"

if [[ ! -x "${python}" ]]; then
  echo "PhotoSift virtual environment is missing; run: uv sync --locked" >&2
  exit 2
fi
for command in git cmake ninja nvcc gcc-13 g++-13; do
  if ! command -v "${command}" >/dev/null; then
    echo "Required build command is missing: ${command}" >&2
    exit 2
  fi
done
if [[ ! -f /usr/include/x86_64-linux-gnu/cudnn.h ]]; then
  echo "cuDNN development headers are missing." >&2
  exit 2
fi

mkdir -p "${work_root}"
if [[ ! -d "${source_dir}/.git" ]]; then
  git clone --depth 1 --branch "${opencv_version}" \
    https://github.com/opencv/opencv.git "${source_dir}"
fi
if [[ ! -d "${contrib_dir}/.git" ]]; then
  git clone --depth 1 --branch "${opencv_version}" \
    https://github.com/opencv/opencv_contrib.git "${contrib_dir}"
fi

cmake -S "${source_dir}" -B "${build_dir}" -G Ninja \
  -D CMAKE_BUILD_TYPE=Release \
  -D CMAKE_INSTALL_PREFIX="${venv}" \
  -D CMAKE_C_COMPILER=/usr/bin/gcc-13 \
  -D CMAKE_CXX_COMPILER=/usr/bin/g++-13 \
  -D CMAKE_CUDA_COMPILER=/usr/bin/nvcc \
  -D CMAKE_CUDA_HOST_COMPILER=/usr/bin/g++-13 \
  -D CMAKE_INSTALL_RPATH="${venv}/lib" \
  -D CUDA_TOOLKIT_ROOT_DIR=/usr/lib/cuda \
  -D CUDA_ARCH_BIN="${cuda_arch}" \
  -D OPENCV_EXTRA_MODULES_PATH="${contrib_dir}/modules" \
  -D CUDNN_INCLUDE_DIR=/usr/include/x86_64-linux-gnu \
  -D CUDNN_LIBRARY=/usr/lib/x86_64-linux-gnu/libcudnn.so \
  -D WITH_CUDA=ON \
  -D WITH_CUDNN=ON \
  -D WITH_CUBLAS=ON \
  -D OPENCV_DNN_CUDA=ON \
  -D WITH_OPENCL=OFF \
  -D WITH_GTK=OFF \
  -D WITH_QT=OFF \
  -D WITH_FFMPEG=OFF \
  -D BUILD_LIST=core,cudev,imgproc,imgcodecs,dnn,objdetect,python3 \
  -D BUILD_TESTS=OFF \
  -D BUILD_PERF_TESTS=OFF \
  -D BUILD_EXAMPLES=OFF \
  -D BUILD_opencv_apps=OFF \
  -D BUILD_opencv_cudev=ON \
  -D BUILD_JAVA=OFF \
  -D BUILD_opencv_python3=ON \
  -D PYTHON3_EXECUTABLE="${python}" \
  -D PYTHON3_INCLUDE_DIR="${python_include}" \
  -D PYTHON3_NUMPY_INCLUDE_DIRS="${numpy_include}" \
  -D OPENCV_PYTHON3_INSTALL_PATH="${site_packages}"

cmake --build "${build_dir}" --parallel "${PHOTOSIFT_CUDA_BUILD_JOBS:-4}"

# The PyPI wheel's package would otherwise shadow the locally built extension.
# Keep it recoverable; `uv sync --reinstall-package opencv-python-headless`
# restores the ordinary CPU runtime at any time.
if [[ -d "${site_packages}/cv2" ]]; then
  backup="${work_root}/cpu-wheel-cv2-backup-$(date +%Y%m%d-%H%M%S)"
  mv "${site_packages}/cv2" "${backup}"
fi
cmake --install "${build_dir}"

"${python}" - <<'PY'
import cv2

build = cv2.getBuildInformation()
cuda_build = any(
    line.strip().startswith("NVIDIA CUDA:")
    and line.split(":", 1)[1].strip().startswith("YES")
    for line in build.splitlines()
)
devices = cv2.cuda.getCudaEnabledDeviceCount()
print(f"OpenCV {cv2.__version__}")
print(f"CUDA build: {cuda_build}")
print(f"CUDA devices: {devices}")
if not cuda_build or devices < 1:
    raise SystemExit("CUDA OpenCV verification failed")
PY


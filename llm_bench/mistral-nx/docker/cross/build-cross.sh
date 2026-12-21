#!/bin/bash
# build-cross.sh <llama.cpp source dir> : cross-build llama.cpp (CUDA 11.4, SM72, RPC) for Jetson Xavier NX
# on an x86_64 Docker host.
# Output: <src>/build/bin (aarch64). ~5 min with -j16 (vs hours on a Xavier NX with -j2).
# Then copy <src>/build/bin to a Jetson and build the runtime image:
#   docker build -t xavier-llama:mistral-nx -f docker/runtime.Dockerfile <src>/build/bin
set -euo pipefail
src=$(cd "$1" && pwd); here=$(cd "$(dirname "$0")" && pwd)
docker image inspect xavier-cross:cuda11.4 >/dev/null 2>&1 || docker build -t xavier-cross:cuda11.4 "$here"
mkdir -p "$here/ccache"
run() { docker run --rm -u "$(id -u):$(id -g)" -e CCACHE_DIR=/ccache -e HOME=/tmp -v "$here/ccache:/ccache" \
          -v "$here/toolchain-aarch64.cmake:/toolchain.cmake:ro" -v "$src:$src" -w "$src" xavier-cross:cuda11.4 "$@"; }
run cmake -S . -B build -G Ninja -DCMAKE_TOOLCHAIN_FILE=/toolchain.cmake -DGGML_CUDA=ON -DGGML_RPC=ON \
    -DCMAKE_CUDA_ARCHITECTURES=72 -DCMAKE_BUILD_TYPE=Release -DLLAMA_BUILD_SERVER=ON -DLLAMA_CURL=OFF -DLLAMA_OPENSSL=OFF \
    -DGGML_NATIVE=OFF -DGGML_CPU_ARM_ARCH=armv8.2-a
run cmake --build build -j"$(nproc)" --target llama-server ggml-rpc-server llama-bench llama-cli
file "$src/build/bin/llama-server"

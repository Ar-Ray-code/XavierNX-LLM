# x86_64 -> aarch64 cross toolchain for llama.cpp on Jetson Xavier NX (L4T R35 / Ubuntu 20.04 / CUDA 11.4, SM72).
# host: x86 nvcc 11.4 + aarch64 gcc 9; target CUDA headers/libs: the Jetson r35.1 arm64 debs (extracted, not installed).
FROM ubuntu:20.04
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates wget gnupg git python3-pip \
      g++-aarch64-linux-gnu gcc-aarch64-linux-gnu ccache ninja-build && \
    wget -q https://developer.download.nvidia.com/compute/cuda/repos/ubuntu2004/x86_64/cuda-keyring_1.1-1_all.deb && \
    dpkg -i cuda-keyring_1.1-1_all.deb && apt-get update && \
    apt-get install -y --no-install-recommends cuda-nvcc-11-4 cuda-cudart-dev-11-4 && \
    python3 -m pip install --no-cache-dir cmake==3.31.10 && rm -rf /var/lib/apt/lists/*
ARG J=https://repo.download.nvidia.com/jetson/common/pool/main
RUN mkdir /debs && cd /debs && \
    for f in c/cuda-cudart/cuda-cudart-11-4_11.4.243-1_arm64.deb c/cuda-cudart/cuda-cudart-dev-11-4_11.4.243-1_arm64.deb \
             c/cuda-cudart/cuda-driver-dev-11-4_11.4.243-1_arm64.deb c/cuda-thrust/cuda-cccl-11-4_11.4.222-1_arm64.deb \
             c/cuda-nvml-dev/cuda-nvml-dev-11-4_11.4.239-1_arm64.deb \
             libc/libcublas/libcublas-11-4_11.6.6.23-1_arm64.deb libc/libcublas/libcublas-dev-11-4_11.6.6.23-1_arm64.deb; do \
      wget -q $J/$f && dpkg-deb -x $(basename $f) /; done && rm -rf /debs && \
    ls /usr/local/cuda-11.4/targets/aarch64-linux/lib | grep -E "libcublas.so|libcudart.so"
# nvcc's own target headers (crt/*, fatbinary etc.) for aarch64: take only the include dir of the arm64 nvcc deb
RUN cd /tmp && wget -q $J/c/cuda-nvcc/cuda-nvcc-11-4_11.4.239-1_arm64.deb && dpkg-deb -x cuda-nvcc-11-4_11.4.239-1_arm64.deb x && \
    cp -rn x/usr/local/cuda-11.4/targets/aarch64-linux/include/. /usr/local/cuda-11.4/targets/aarch64-linux/include/ && \
    ls /usr/local/cuda-11.4/targets/aarch64-linux/include/crt | head -3 && rm -rf /tmp/x /tmp/*.deb
ENV PATH=/usr/local/cuda-11.4/bin:${PATH}

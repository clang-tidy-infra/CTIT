FROM docker.io/library/ubuntu:26.04 AS libcxx24

# libc++ development packages conflict across versions. Copy a self-contained
# installation from this stage instead of replacing the runner's libc++ 21.
RUN apt-get update && \
    apt-get install -y ca-certificates curl patchelf && \
    curl -fsSL https://apt.llvm.org/llvm-snapshot.gpg.key \
        -o /etc/apt/trusted.gpg.d/apt.llvm.org.asc && \
    echo 'deb https://apt.llvm.org/resolute/ llvm-toolchain-resolute main' \
        > /etc/apt/sources.list.d/llvm.list && \
    apt-get update && \
    apt-get install -y libc++-24-dev libc++abi-24-dev && \
    mkdir -p /opt/ctit/libcxx-24/include /opt/ctit/libcxx-24/lib && \
    cp -RL /usr/lib/llvm-24/include/c++ /opt/ctit/libcxx-24/include/ && \
    cp -L /usr/lib/llvm-24/lib/libc++*.so* /opt/ctit/libcxx-24/lib/ && \
    patchelf --set-rpath '$ORIGIN' /opt/ctit/libcxx-24/lib/libc++.so.1

FROM docker.io/library/ubuntu:26.04

ENV DEBIAN_FRONTEND=noninteractive

RUN apt-get update && \
    apt-get install -y \
    cmake \
    curl \
    ninja-build \
    pkg-config \
    build-essential \
    libstdc++-13-dev \
    mold \
    python3 \
    python3-dev \
    python-is-python3 \
    python3-argcomplete \
    python3-yaml \
    zlib1g-dev \
    libgmp-dev \
    flex \
    bison \
    libx11-dev \
    libxrandr-dev \
    libxcursor-dev \
    libxi-dev \
    libudev-dev \
    libgl-dev \
    libflac-dev \
    libogg-dev \
    libvorbis-dev \
    libpsl-dev \
    libidn2-dev \
    libldap2-dev \
    sccache \
    zip \
    unzip \
    wget \
    git \
    gh \
    ca-certificates \
    lsb-release \
    gnupg \
    software-properties-common && \
    apt-get clean && \
    rm -rf /var/lib/apt/lists/*

RUN curl -fSL --retry 3 https://apt.llvm.org/llvm.sh -o /tmp/llvm.sh && \
    bash /tmp/llvm.sh 21 && \
    rm /tmp/llvm.sh && \
    apt-get clean && \
    rm -rf /var/lib/apt/lists/*

RUN apt-get update && \
    apt-get install -y libc++-21-dev libc++abi-21-dev clang-22 && \
    apt-get clean && \
    rm -rf /var/lib/apt/lists/*

COPY --from=libcxx24 /opt/ctit/libcxx-24/ /opt/ctit/libcxx-24/

ENV CC=clang-21
ENV CXX=clang++-21
ENV LLVM_USE_LINKER=mold

COPY toolchains/ /opt/ctit/toolchains/
RUN sed -i "s/@TRIPLE@/$(gcc -dumpmachine)/g" /opt/ctit/toolchains/*.json
ENV CTIT_TOOLCHAIN_DIR=/opt/ctit/toolchains

# Create a new user with id 1001 as that is the user id that
# Github Actions uses to perform the checkout action.
RUN useradd gha -u 1001 -m -s /bin/bash
RUN usermod -aG sudo gha
RUN echo '%sudo ALL=(ALL) NOPASSWD:ALL' >> /etc/sudoers
USER gha
WORKDIR /home/gha

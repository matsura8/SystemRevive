# llama.cpp for the ISO: CPU only, one build that picks the best code for the
# processor when it starts (SSE4.2 up to AVX-512).
# Everything comes from this one state of Debian: the same source always gives the same result (docs/reproducible.md).
ARG DEBIAN=debian:trixie-20261218@sha256:db311a288aef4e4e0a3c2c1de9a948150774c7a16ac449fc117c899faff8902c
FROM ${DEBIAN} AS build
ARG SNAPSHOT=20261228T000000Z
RUN sed -i "s|http://deb.debian.org/debian|http://snapshot.debian.org/archive/debian|; s|^URIs:.*|&/$SNAPSHOT|" /etc/apt/sources.list.d/debian.sources \
 && printf 'Acquire::Check-Valid-Until "false";\nAcquire::Retries "5";\n' > /etc/apt/apt.conf.d/90snapshot
ARG LLAMA_TAG=b13598
ARG LLAMA_SHA256=b4bcbaa285e4c337814d0f836705d652a6bacae4f749ae99dd51b286b2308c89
RUN apt-get update && apt-get install -y --no-install-recommends \
      cmake ninja-build g++ curl ca-certificates python3 \
 && rm -rf /var/lib/apt/lists/*
WORKDIR /w
RUN curl -fsSL -o src.tar.gz "https://github.com/ggml-org/llama.cpp/archive/refs/tags/${LLAMA_TAG}.tar.gz" \
 && sha256sum src.tar.gz && ls -l src.tar.gz \
 && { [ -z "${LLAMA_SHA256}" ] || echo "${LLAMA_SHA256}  src.tar.gz" | sha256sum -c -; } \
 && mkdir src && tar -C src --strip-components=1 -xzf src.tar.gz
RUN cmake -S src -B b -G Ninja -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX=/opt/llama \
      -DCMAKE_INSTALL_RPATH='$ORIGIN;$ORIGIN/../lib' -DCMAKE_BUILD_WITH_INSTALL_RPATH=ON \
      -DGGML_NATIVE=OFF -DGGML_BACKEND_DL=ON -DGGML_CPU_ALL_VARIANTS=ON -DBUILD_SHARED_LIBS=ON \
      -DLLAMA_BUILD_TESTS=OFF -DLLAMA_BUILD_EXAMPLES=OFF -DLLAMA_OPENSSL=OFF -DLLAMA_CURL=OFF -DLLAMA_BUILD_UI=OFF -DLLAMA_USE_PREBUILT_UI=OFF \
 && cmake --build b --target llama-server llama-bench llama-quantize -- -j 16 \
 && mkdir -p /opt/llama && cp -a b/bin/*.so* b/bin/llama-server b/bin/llama-bench b/bin/llama-quantize /opt/llama/ \
 && cp src/LICENSE /opt/llama/ && strip --strip-unneeded /opt/llama/*.so* /opt/llama/llama-*

FROM ${DEBIAN}
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 libstdc++6 python3 \
 && rm -rf /var/lib/apt/lists/*
COPY --from=build /opt/llama /opt/llama
WORKDIR /src

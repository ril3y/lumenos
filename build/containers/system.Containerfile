ARG BUILDER_BASE=debian:trixie-slim@sha256:8aa5a7bf5a1955bddbe7d74fcdd0b91ab30e74362a8b73af672b0481b35b44a0
FROM ${BUILDER_BASE}
COPY build/locks/userspace.json /usr/share/lumenos-userspace-lock.json
# libxml2 is the runtime library of the GC520 SDK's host wayland-scanner (the SDK
# ships the scanner, not its libraries).
# HTTP transport here still uses Debian's signed repository metadata. The fixed
# snapshot and base digest avoid using a live bootstrap mirror just to obtain CA.
RUN rm -f /etc/apt/sources.list.d/* && \
    printf 'deb [check-valid-until=no] http://snapshot.debian.org/archive/debian/20261204T000000Z/ trixie main\n' > /etc/apt/sources.list && \
    apt-get update && apt-get install -y --no-install-recommends \
      ca-certificates python3 git build-essential gcc-aarch64-linux-gnu binutils-aarch64-linux-gnu \
      libc6-dev-arm64-cross gpgv debian-archive-keyring \
      make patch bc bison flex libssl-dev libelf-dev device-tree-compiler kmod \
      debootstrap qemu-user-static dosfstools e2fsprogs xz-utils mtools \
      zstd cpio pkg-config file fakeroot squashfs-tools \
      libxml2 && \
    dpkg-query -W -f='${binary:Package}\t${Version}\t${Architecture}\n' \
      > /usr/share/lumenos-builder-packages.tsv && \
    rm -rf /var/lib/apt/lists/*
ENV ARCH=arm64 CROSS_COMPILE=aarch64-linux-gnu- LC_ALL=C TZ=UTC
WORKDIR /workspace

# syntax=docker/dockerfile:1
ARG UBUNTU_IMAGE
FROM ${UBUNTU_IMAGE} AS builder
ARG CACHEBUST
ENV DEBIAN_FRONTEND=noninteractive \
    PATH=/opt/rust/bin:$PATH \
    CARGO_NET_GIT_FETCH_WITH_CLI=true \
    CARGO_REGISTRIES_CRATES_IO_PROTOCOL=sparse \
    CARGO_BUILD_JOBS=1 \
    CARGO_INCREMENTAL=0 \
    CARGO_PROFILE_RELEASE_DEBUG=false \
    CARGO_PROFILE_RELEASE_STRIP=symbols
COPY scripts/package-update.sh /build-scripts/package-update.sh
COPY tools/__init__.py tools/network.py tools/process.py tools/source_build.py /build-tools/tools/
WORKDIR /build-tools
# hadolint ignore=DL3008
RUN test -n "$CACHEBUST" && sh /build-scripts/package-update.sh apt-get update --error-on=any \
    && sh /build-scripts/package-update.sh apt-get upgrade -y \
    && sh /build-scripts/package-update.sh apt-get install -y --no-install-recommends \
       python3 build-essential ca-certificates curl git pkg-config libssl-dev libclang-dev \
       lld protobuf-compiler flatbuffers-compiler xz-utils \
    && rm -rf /var/lib/apt/lists/*
COPY build/inputs.json build/rust.tar.xz build/console.zip /inputs/
COPY patches/ /inputs/patches/
RUN python3 -c 'import hashlib,json,pathlib; p=pathlib.Path("/inputs/rust.tar.xz"); assert hashlib.sha256(p.read_bytes()).hexdigest()==json.loads(pathlib.Path("/inputs/inputs.json").read_text())["rust"]["sha256"]' \
    && mkdir /rust-installer \
    && tar -xJf /inputs/rust.tar.xz -C /rust-installer --strip-components=1 \
    && /rust-installer/install.sh --prefix=/opt/rust --components=rustc,cargo,rust-std-x86_64-unknown-linux-gnu,rustfmt-preview --disable-ldconfig \
    && rm -rf /rust-installer
RUN --mount=type=cache,target=/usr/local/cargo/registry,sharing=locked \
    --mount=type=cache,target=/usr/local/cargo/git,sharing=locked \
    --mount=type=cache,target=/src/rustfs/target,id=rustfs-amd64-target,sharing=locked \
    --mount=type=cache,target=/src/rc/target,id=rc-amd64-target,sharing=locked \
    CARGO_HOME=/usr/local/cargo python3 -m tools.source_build

FROM ${UBUNTU_IMAGE} AS runtime
ARG CACHEBUST
ENV DEBIAN_FRONTEND=noninteractive
COPY scripts/package-update.sh /build-scripts/package-update.sh
# Ubuntu ships Pebble outside dpkg, so apt upgrades cannot patch its embedded Go runtime.
# RustFS starts through its own entrypoint and does not use Pebble.
# hadolint ignore=DL3008
RUN test -n "$CACHEBUST" && sh /build-scripts/package-update.sh apt-get update --error-on=any \
    && sh /build-scripts/package-update.sh apt-get upgrade -y \
    && sh /build-scripts/package-update.sh apt-get install -y --no-install-recommends \
       ca-certificates curl jq tzdata coreutils libssl3t64 libgcc-s1 libstdc++6 \
    && rm -rf /var/lib/apt/lists/* /build-scripts \
    && rm -f /usr/bin/pebble
RUN groupadd --gid 10001 rustfs && useradd --uid 10001 --gid 10001 --no-create-home rustfs \
    && mkdir -p /data/.rustfs/events /data/.rustfs/audit /logs /opt/rustfs /etc/rustfs \
    && ln -s /data/.rustfs/events /opt/rustfs/events \
    && ln -s /data/.rustfs/audit /opt/rustfs/audit \
    && chown -R 10001:10001 /data /logs && chmod 0750 /data /logs
COPY --from=builder /output/rustfs /output/rc /usr/bin/
COPY --from=builder /output/entrypoint.sh /etc/rustfs/entrypoint.sh
COPY --from=builder /output/bootstrap/ /etc/rustfs/bootstrap/
COPY --from=builder /output/licenses/ /licenses/
COPY --from=builder /output/rustfs-Cargo.lock /output/rc-Cargo.lock /output/rustfs-cargo-metadata.json /output/rc-cargo-metadata.json /usr/share/rustfs-build/
RUN chmod 775 /usr/bin/rustfs /usr/bin/rc /etc/rustfs/entrypoint.sh \
    && ln -s /etc/rustfs/entrypoint.sh /entrypoint.sh \
    && ldd /usr/bin/rustfs /usr/bin/rc > /tmp/runtime-links \
    && ! grep -q 'not found' /tmp/runtime-links && rm /tmp/runtime-links
ENV RUSTFS_VOLUMES=/data \
    RUSTFS_CONSOLE_CORS_ALLOWED_ORIGINS="*" \
    RUSTFS_OBS_LOGGER_LEVEL=warn \
    RUSTFS_OBS_LOG_DIRECTORY=/logs \
    RUSTFS_OBS_ENVIRONMENT=production
EXPOSE 9000 9001
VOLUME ["/data"]
USER 10001:10001
ENTRYPOINT ["/etc/rustfs/entrypoint.sh"]
CMD ["rustfs"]

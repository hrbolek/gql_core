# syntax=docker/dockerfile:1
#
# auth_core - Rust implementation, production image.
#
# Multi-stage: the Rust toolchain compiles a static-ish release binary, the
# runtime image only carries the binary and a CA bundle. The build context is
# `implementations/rust`.
#
# Build:
#
#   docker build -t auth_core-rust:rc1 implementations/rust
#
# The dependency layer is cached separately from the source, so a change to a
# `.rs` file does not re-download and re-compile every crate.

ARG RUST_IMAGE=rust:1.90-slim-bookworm
ARG RUNTIME_IMAGE=debian:bookworm-slim

###############################################################
# Compile
###############################################################
FROM ${RUST_IMAGE} AS build

WORKDIR /src

# A stub main keeps the dependency layer valid when only the source changes.
COPY Cargo.toml Cargo.lock* ./
RUN mkdir -p src \
    && echo "fn main() {}" > src/main.rs \
    && cargo build --release \
    && rm -rf src

COPY src ./src
# `touch` forces a rebuild of the crate itself after the stub build.
RUN touch src/main.rs && cargo build --release

###############################################################
# Runtime
###############################################################
FROM ${RUNTIME_IMAGE} AS runtime

ENV RUST_LOG=info \
    PORT=8000

# curl is used by the compose healthcheck; ca-certificates is needed for the
# TLS connection to PostgreSQL when the deployment uses one.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY --from=build /src/target/release/auth_core /app/auth_core

RUN groupadd --system app \
    && useradd --system --gid app --home-dir /app --shell /usr/sbin/nologin app \
    && chown -R app:app /app

USER app

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD curl --fail --silent --show-error http://127.0.0.1:8000/health || exit 1

ENTRYPOINT ["/app/auth_core"]

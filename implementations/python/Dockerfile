# syntax=docker/dockerfile:1
#
# auth_core - Python implementation, production image.
#
# The build context is `implementations/python`, so the image contains only this
# implementation. The shared contract (`contract/`) is not baked in: the schema
# is applied by the `migrate` service of the stack, and the conformance file is
# mounted into the test runner.
#
# Build:
#
#   docker build -t auth_core-python:rc1 implementations/python
#
# The container runs as an unprivileged user and starts uvicorn directly. It
# never drops the database and never seeds demo data: both are opt-in through
# environment variables and are off by default in the stack compose file.

ARG PYTHON_IMAGE=python:3.13-slim-bookworm

###############################################################
# Build the virtual environment
###############################################################
FROM ${PYTHON_IMAGE} AS builder

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1

# asyncpg and the uoishelpers dependency need a compiler; the runtime stage
# does not, so the toolchain stays in this stage.
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        build-essential \
        libffi-dev \
        libssl-dev \
        pkg-config \
    && rm -rf /var/lib/apt/lists/*

RUN python -m venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH

WORKDIR /build
COPY requirements.txt ./
RUN pip install -r requirements.txt

###############################################################
# Runtime
###############################################################
FROM ${PYTHON_IMAGE} AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH=/opt/venv/bin:$PATH

# curl is used by the compose healthcheck; tini reaps the child processes of
# uvicorn so a stopped container does not leave zombies behind.
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        ca-certificates \
        curl \
        tini \
    && rm -rf /var/lib/apt/lists/*

COPY --from=builder /opt/venv /opt/venv

WORKDIR /app
COPY src ./src

RUN groupadd --system app \
    && useradd --system --gid app --home-dir /app --shell /usr/sbin/nologin app \
    && chown -R app:app /app

USER app

EXPOSE 8000

# The healthcheck queries the database, not just the process, so a container
# that lost its database is reported unhealthy instead of silently failing
# every authorization check.
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD curl --fail --silent --show-error http://127.0.0.1:8000/health || exit 1

ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["uvicorn", "src.ApiDefinitions.app:app", "--host", "0.0.0.0", "--port", "8000"]

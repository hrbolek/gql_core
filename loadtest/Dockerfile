# syntax=docker/dockerfile:1
#
# Locust load test image for every auth_core implementation.
#
# One image, one locustfile. The implementation under test is chosen at run time
# by AUTH_CORE_TARGET, so the same image measures Python, C# and Rust with the
# same requests and the same think time. That is what makes the numbers
# comparable.
#
# Build:
#
#   docker build -t auth_core-locust:rc1 loadtest

FROM python:3.13-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1

RUN pip install "locust==2.32.5"

WORKDIR /loadtest
COPY locustfile.py ./

RUN groupadd --system locust \
    && useradd --system --gid locust --home-dir /loadtest --shell /usr/sbin/nologin locust \
    && chown -R locust:locust /loadtest

USER locust

# The web UI is the default; CI runs the container with `--headless`.
EXPOSE 8089

ENTRYPOINT ["locust", "-f", "/loadtest/locustfile.py"]
CMD ["--web-host", "0.0.0.0", "--web-port", "8089"]

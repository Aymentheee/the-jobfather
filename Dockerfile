# The Jobfather — web UI + CLI in one image.
#
# Your private files stay on your machine: mount the folder holding config.yaml,
# profile_fr.yaml / profile_en.yaml, master_cv.tex and .env at /data.
#
#   docker build -t jobfather .
#   docker run --rm -p 8501:8501 -v "$PWD":/data jobfather           # web UI
#   docker run --rm -v "$PWD":/data jobfather jobfather watch         # any CLI command
#
# Form pre-filling drives YOUR Chrome over CDP: set browser.cdp_url to
# http://host.docker.internal:9222 and add --add-host=host.docker.internal:host-gateway.
FROM python:3.12-slim-bookworm

ENV PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH="/opt/venv/bin:$PATH" \
    PLAYWRIGHT_BROWSERS_PATH=/opt/playwright

# libatomic1: needed by the Node.js runtime bundled with Playwright (before it can
# install the browser's own dependencies with --with-deps).
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl fontconfig libatomic1 \
    && rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:0.13.9 /uv /usr/local/bin/uv

# Tectonic (XeTeX engine that compiles the CV), pinned static musl build: the glibc
# build needs glibc >= 2.38, newer than Debian bookworm. TeX packages download on
# first use.
ARG TECTONIC_VERSION=0.17.0
RUN curl --proto '=https' --tlsv1.2 -fsSL \
      "https://github.com/tectonic-typesetting/tectonic/releases/download/tectonic%40${TECTONIC_VERSION}/tectonic-${TECTONIC_VERSION}-x86_64-unknown-linux-musl.tar.gz" \
    | tar -xz -C /usr/local/bin tectonic \
    && tectonic --version

WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
COPY src ./src
RUN uv sync --frozen --no-dev \
    && playwright install --with-deps chromium

# Theme is read from the working directory or ~/.streamlit: ship it globally.
COPY .streamlit/config.toml /root/.streamlit/config.toml
COPY config.example.yaml profile.example.yaml /app/

WORKDIR /data
EXPOSE 8501
CMD ["jobfather", "ui", "--address", "0.0.0.0", "--port", "8501"]

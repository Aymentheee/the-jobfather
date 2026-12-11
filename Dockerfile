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

# Runtime libraries of tectonic's glibc build (fonts, shaping, unicode, TLS).
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl fontconfig \
       libfontconfig1 libfreetype6 libgraphite2-3 libharfbuzz0b libicu72 libpng16-16 libssl3 \
    && rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:0.13.9 /uv /usr/local/bin/uv

# Tectonic (XeTeX engine that compiles the CV); TeX packages download on first use.
RUN curl --proto '=https' --tlsv1.2 -fsSL https://drop-sh.fullyjustified.net | sh \
    && mv tectonic /usr/local/bin/ \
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

# aiUnited Render router dev stand-in — LiteLLM proxy on Render free tier.
# Lean image for 512 MB RAM: python:3.12-slim + only the litellm package.
# LiteLLM pinned to 1.113.0 — verified on PyPI 2026-12-09 (released
# 2026-12-08, not yanked). Do NOT use 1.82.7, 1.82.8 or 1.107.0 (those
# releases were published by attackers and quarantined by PyPI).
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# Install only the proxy package (no dev/test extras) to keep the image
# small and the 512 MB Render free instance happy. The [proxy] extra is
# REQUIRED: plain `pip install litellm` omits proxy dependencies
# (e.g. websockets) and `litellm --config ...` fails at boot with
# "Missing dependency ... Run `pip install 'litellm[proxy]'`" —
# found by the local boot test 2026-12-09.
RUN pip install --no-cache-dir "litellm[proxy]==1.113.0"

COPY render-litellm-config.yaml ./render-litellm-config.yaml
COPY compression.py ./compression.py
COPY compression_callback.py ./compression_callback.py

# Render injects $PORT at runtime (default 4000 if unset, for local runs).
# Shell form is deliberate: exec-form CMD would not expand $PORT.
# Bind 0.0.0.0 — Render routes public traffic to the container's $PORT.
CMD ["sh", "-c", "litellm --config render-litellm-config.yaml --port ${PORT:-4000} --host 0.0.0.0"]

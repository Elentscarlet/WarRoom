FROM python:3.12-slim

ARG INSTALL_GEMINI_CLI=false
ARG INSTALL_NODE_GEMINI_CLI=false

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HOME=/home/warroom \
    PATH="/app/runtime/bin:/home/warroom/.local/bin:${PATH}" \
    WARROOM_HOST=0.0.0.0 \
    WARROOM_PORT=8765 \
    WARROOM_DATA_DIR=/app/warroom/data \
    WARROOM_AI_DIR=/app/runtime

WORKDIR /app

RUN useradd --system --create-home --home-dir /home/warroom --uid 10001 warroom \
    && mkdir -p /app/runtime/logs/ai /home/warroom/.gemini/antigravity-cli

# Optional: build with --build-arg INSTALL_GEMINI_CLI=true to install Google Antigravity CLI (`agy`, no Node.js needed).
# Use `su -p` (preserve env) so build-time HTTP_PROXY / HTTPS_PROXY args reach install.sh.
RUN if [ "$INSTALL_GEMINI_CLI" = "true" ]; then \
        apt-get update && apt-get install -y --no-install-recommends curl ca-certificates \
        && su -p warroom -s /bin/bash -c "HOME=/home/warroom curl -fsSL https://antigravity.google/cli/install.sh | bash" \
        && rm -rf /var/lib/apt/lists/*; \
    fi

# Optional fallback: build with --build-arg INSTALL_NODE_GEMINI_CLI=true to bundle Node.js 22 + @google/gemini-cli.
RUN if [ "$INSTALL_NODE_GEMINI_CLI" = "true" ]; then \
        apt-get update && apt-get install -y --no-install-recommends curl ca-certificates gnupg \
        && curl -fsSL https://deb.nodesource.com/setup_22.x | bash - \
        && apt-get install -y --no-install-recommends nodejs \
        && npm install -g @google/gemini-cli \
        && npm cache clean --force \
        && rm -rf /var/lib/apt/lists/*; \
    fi

# Release bundles include both Linux wheels. Keep the wheel files out of the image.
ARG NUMPY_INDEX_URL=https://pypi.org/simple
RUN --mount=type=bind,source=docker/numpy,target=/wheels \
    set -eu; \
    set -- /wheels/numpy-*.whl; \
    if [ -f "$1" ]; then \
        python -m pip install --no-cache-dir --no-index --find-links=/wheels --require-hashes -r /wheels/requirements.txt; \
    else \
        python -m pip install --no-cache-dir --index-url "$NUMPY_INDEX_URL" --only-binary=:all: "numpy>=1.26,<3"; \
    fi; \
    python -c "import numpy; print('NumPy', numpy.__version__)"
COPY rl/east_v3/__init__.py rl/east_v3/combat_solver.py rl/east_v3/env.py rl/east_v3/front.py rl/east_v3/inference.py rl/east_v3/movement_search.py rl/east_v3/search.py rl/east_v3/v31_best.npz rl/east_v3/v32_best.npz /app/rl/east_v3/
COPY rl/east_v33/__init__.py rl/east_v33/runtime.py rl/east_v33/player.py rl/east_v33/micro.py rl/east_v33/search.py rl/east_v33/v33_best.npz /app/rl/east_v33/
COPY VERSION /app/VERSION
COPY server/warroom_server /app/server/warroom_server
COPY warroom/data /app/warroom/data

RUN chown -R warroom:warroom /app /home/warroom
USER warroom

EXPOSE 8765

HEALTHCHECK --interval=30s --timeout=5s --start-period=5s --retries=3 \
    CMD python -c "import os, urllib.request; port = os.environ.get('WARROOM_PORT') or os.environ.get('PORT') or '8765'; urllib.request.urlopen(f'http://127.0.0.1:{port}/health', timeout=3)"

CMD ["python", "-m", "server.warroom_server"]

FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    WARROOM_HOST=0.0.0.0 \
    WARROOM_PORT=8765 \
    WARROOM_DATA_DIR=/app/warroom/data \
    WARROOM_AI_DIR=/app/runtime

WORKDIR /app

# Pure Python stdlib server — no third-party pip packages required.
COPY VERSION /app/VERSION
COPY server/warroom_server /app/server/warroom_server
COPY warroom/data /app/warroom/data

RUN useradd --system --no-create-home --uid 10001 warroom \
    && mkdir -p /app/runtime/logs/ai \
    && chown -R warroom:warroom /app
USER warroom

EXPOSE 8765

HEALTHCHECK --interval=30s --timeout=5s --start-period=5s --retries=3 \
    CMD python -c "import os, urllib.request; port = os.environ.get('WARROOM_PORT') or os.environ.get('PORT') or '8765'; urllib.request.urlopen(f'http://127.0.0.1:{port}/health', timeout=3)"

CMD ["python", "-m", "server.warroom_server"]

# Consistency Radar API + dashboard in one image.
# Build from the repository root:  docker build -f docker/Dockerfile -t consistency-radar .
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    DATABASE_URL=sqlite:////data/consistency_radar.db \
    SOURCE_STORAGE_PATH=/data/storage \
    FRONTEND_PATH=/srv/consistency-radar/frontend

WORKDIR /srv/consistency-radar

# Dependencies first so code changes do not invalidate the install layer.
COPY pyproject.toml README.md ./
COPY backend ./backend
RUN pip install .

COPY frontend ./frontend
COPY evaluation ./evaluation

RUN useradd --system --uid 10001 --home-dir /srv/consistency-radar radar \
    && mkdir -p /data/storage \
    && chown -R radar /data
USER radar

VOLUME ["/data"]
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4)"

# One worker: analysis runs are tracked in-process (see README, background runs).
CMD ["uvicorn", "app.main:app", "--app-dir", "backend", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]

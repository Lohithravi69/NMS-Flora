# NMS Flora - 24/7 Cloud Server Container
FROM python:3.12-slim

WORKDIR /app

# Create non-root user and persistent /data directories
RUN groupadd --gid 10001 nmsflora \
    && useradd --uid 10001 --gid nmsflora --shell /usr/sbin/nologin --create-home nmsflora \
    && mkdir -p /data/local_data /data/archive \
    && chown -R nmsflora:nmsflora /data /app

# Environment paths mapped to /data persistent volume
ENV PYTHONUNBUFFERED=1 \
    PORT=8080 \
    NMS_FLORA_DB=/data/nms_flora.db \
    NMS_FLORA_LOCAL_DIR=/data/local_data \
    NMS_FLORA_ARCHIVE=/data/archive \
    NMS_FLORA_TZ=Asia/Kolkata \
    NMS_FLORA_PUBLIC_URL=""

# Copy project files
COPY --chown=nmsflora:nmsflora src/ /app/src/
COPY --chown=nmsflora:nmsflora PROJECT_SPECIFICATION.md /app/

VOLUME ["/data"]

EXPOSE 8080

USER nmsflora

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\", \"8080\")}/api/health', timeout=3)"]

CMD ["python", "src/web/app.py"]

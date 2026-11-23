# NMS Flora - 24/7 Cloud Server Container
FROM python:3.11-slim

WORKDIR /app

# Set environment
ENV PYTHONUNBUFFERED=1 \
    PORT=8080 \
    NMS_FLORA_DB=/data/nms_flora.db \
    NMS_FLORA_LOCAL_DIR=/data/local_data \
    NMS_FLORA_ARCHIVE=/data/archive \
    NMS_FLORA_TZ=Asia/Kolkata

# Create volume mount directory for persistence
RUN mkdir -p /data/local_data /data/archive

# Copy project files
COPY src/ /app/src/
COPY PROJECT_SPECIFICATION.md /app/

VOLUME ["/data"]

EXPOSE 8080

CMD ["python", "src/web/app.py"]

# Dockerfile - WhatsApp live-call audio pipeline (VAD → STT → Brillianture Assistant → TTS)
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# ffmpeg is required by the EdgeTTS fallback decoder.
RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    ca-certificates \
    curl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# WebSocket server the Go bridge connects to.
EXPOSE 8765

HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
    CMD python -c "import socket,sys; s=socket.socket(); sys.exit(s.connect_ex(('127.0.0.1',8765)))" || exit 1

CMD ["python", "-m", "main", "-config", "config.yaml"]

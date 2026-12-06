# Dockerfile - Chat Agent Service

# ARM64 호환 Python 3.12 베이스 이미지
FROM python:3.12-slim

# 작업 디렉토리 설정
WORKDIR /app

# 시스템 의존성 설치 (git, 컴파일 도구, curl)
RUN apt-get update && apt-get install -y \
    git \
    gcc \
    g++ \
    curl \
    libgl1 \
    libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

RUN curl -fsSL https://deb.nodesource.com/setup_22.x | bash - \
    && apt-get install -y --no-install-recommends nodejs \
    && rm -rf /var/lib/apt/lists/*

RUN npm install -g chrome-devtools-mcp@latest

# 의존성 먼저 복사 (Docker 캐시 최적화)
COPY requirements.txt ./

# # uv 설치 및 의존성 설치
RUN pip install --no-cache-dir uv
# RUN uv pip install --system --no-cache -r requirements.txt
RUN --mount=type=cache,target=/root/.cache/uv \
    uv pip install --system -r requirements.txt

# RUN python3 -c "from sentence_transformers import SentenceTransformer; SentenceTransformer('jhgan/ko-sroberta-multitask')"
RUN --mount=type=cache,target=/root/.cache/huggingface \
    python3 -c "from sentence_transformers import SentenceTransformer; SentenceTransformer('jhgan/ko-sroberta-multitask')"

# 애플리케이션 코드 복사
COPY . .

# 환경 변수 기본값 (docker-compose 또는 실행 시 덮어쓰기 가능)
ENV OLLAMA_HOST=http://host.docker.internal:11434
ENV OLLAMA_HOST_STUDIO=http://169.254.204.87:11434
ENV WEB_SEARCH_HOST=http://host.docker.internal:8888/search
ENV CODE_WORK_DIR=/workspace/coding
ENV PROJECT_DIR=/app
ENV MODEL=qwen3.5:4b
ENV MODEL_STUDIO=qwen3.6:27b-coding-mxfp8
ENV MODEL_HEARTBEAT=gemma4:26b
ENV ENABLE_SPEND_LOGGING=false

# 포트 설정
EXPOSE 5000
EXPOSE 8790

# 헬스체크
HEALTHCHECK --interval=30s --timeout=10s --start-period=40s --retries=3 \
    CMD curl -f http://localhost:5000/health || exit 1

# 서버 실행
ENTRYPOINT ["python3", "chat_agent.py"]
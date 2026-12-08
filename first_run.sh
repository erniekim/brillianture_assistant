#!/usr/bin/env bash
# first_run.sh - Brillianture Assistant first-run bootstrap (Docker-based)
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

echo "=== Brillianture Assistant first-run setup (Docker) ==="

# 1. .env
if [[ ! -f .env ]]; then
  if [[ -f .env.example ]]; then
    cp .env.example .env
  else
    echo "❌ .env.example not found. Create .env manually."
    exit 1
  fi
  echo "📝 .env created from .env.example."
  echo "   Fill in required values (AGENT_API_TOKEN, TELEGRAM_BOT_TOKEN, ALLOWED_USERS, OLLAMA_HOST, MYSQL_ROOT_PASSWORD, REDIS_PASSWORD, ...), then rerun this script."
  exit 1
fi

# 2. Required directories and files (bind-mounted paths)
mkdir -p \
  storage/common/wiki \
  Business/Execution_Dashboard \
  whatsapp-live-ai/python-pipeline/voices \
  whatsapp-live-ai/python-pipeline/logs
touch TOPICS.md
touch MEMORY.md
echo "📁 Directories and marker files ready."

# 3. Docker
if ! command -v docker >/dev/null 2>&1; then
  echo "❌ docker not found. Install Docker Desktop first."
  exit 1
fi

# 4. Build and start core services
echo "🐳 Building and starting core services..."
docker compose up -d --build memgraph searxng mysql redis chat-agent

echo "⏳ Waiting for MySQL to become ready..."
for i in $(seq 1 60); do
  if docker compose exec -T mysql mysqladmin ping -h 127.0.0.1 --silent >/dev/null 2>&1; then
    echo "✅ MySQL is ready."
    break
  fi
  sleep 2
done

echo "⏳ Waiting for chat-agent health..."
for i in $(seq 1 60); do
  if curl -fsS http://localhost:8790/api/health >/dev/null 2>&1 || curl -fsS http://localhost:8501 >/dev/null 2>&1; then
    break
  fi
  sleep 2
done

echo ""
echo "✅ Brillianture Assistant is up."
echo "   Streamlit web UI : http://localhost:8501"
echo "   Static dashboard : http://localhost:8000"
echo "   Agent HTTP API   : http://localhost:8790/api/health"
echo "   Voice API health : http://localhost:5001/health"
echo ""
echo "To run ALL services (including WhatsApp voice calls):"
echo "   docker compose up -d --build"
echo ""
echo "Logs: docker compose logs -f chat-agent"
EOF
chmod +x first_run.sh
echo done
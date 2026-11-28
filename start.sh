#!/bin/bash
# AI Manus - Startup script (double-fork detach to survive shell cleanup)
# Usage: bash /home/z/ai-manus/start.sh
#
# Services:
#   1. Backend  :8000  FastAPI (MongoDB Atlas + fakeredis + InstaBox sandbox)
#   2. Frontend :3000  Vite dev server (proxies /api + WS to backend)
#   3. CDP proxy:3010  Rewrites Chromium CDP to InstaBox published port
#                      (mini-services/cdp-proxy) - only started if not running

DIR=$(cd "$(dirname "$0")" && pwd)

# Stop existing backend/frontend instances (keep cdp-proxy if alive)
pkill -f "uvicorn app.main:app" 2>/dev/null
pkill -f "vite --host 0.0.0.0 --port 3000" 2>/dev/null
sleep 2

# Start CDP proxy if not already listening on 3010
if ! ss -tln | grep -q ':3010 '; then
  SANDBOX_API_URL="$(grep -E '^SANDBOX_API_URL=' "$DIR/backend/.env" | head -n1 | cut -d= -f2- | tr -d '"' | tr -d "'")"
  CDP_HOST_ID="${SANDBOX_API_URL#https://8080-}"
  export CDP_UPSTREAM="https://9222-${CDP_HOST_ID}"
  ( cd "$DIR/mini-services/cdp-proxy" && setsid nohup env PORT=3010 bun --hot index.ts \
      > "$DIR/mini-services/cdp-proxy/cdp-proxy.log" 2>&1 < /dev/null & )
  echo "CDP proxy started on :3010"
fi

# Backend (port 8000) - Python FastAPI
cd "$DIR/backend"
( setsid nohup env PYTHONPATH="$DIR/backend" .venv/bin/python -m uvicorn app.main:app \
    --host 0.0.0.0 --port 8000 > "$DIR/backend.log" 2>&1 < /dev/null & )

# Frontend (port 3000) - Vite dev server
cd "$DIR/frontend"
( setsid nohup env BACKEND_URL=http://localhost:8000 npx vite \
    --host 0.0.0.0 --port 3000 > "$DIR/frontend.log" 2>&1 < /dev/null & )

echo "Waiting for services..."
sleep 18

echo -n "Backend  :8000 -> "
curl -s --max-time 8 http://localhost:8000/api/v1/auth/status || echo "FAILED"
echo
echo -n "Frontend :3000 -> "
curl -s --max-time 8 -o /dev/null -w "%{http_code}" http://localhost:3000/ || echo "FAILED"
echo
echo -n "CDP proxy:3010 -> "
curl -s --max-time 8 http://localhost:3010/json/version -o /dev/null -w "%{http_code}" || echo "FAILED"
echo
echo "Logs: $DIR/backend.log | $DIR/frontend.log | mini-services/cdp-proxy/cdp-proxy.log"

#!/bin/bash
# AI Manus — full stack startup script (z.ai sandbox build)
# Services: cdp-proxy (3010) -> backend FastAPI (8000) -> frontend Vite (3000)
set -u
cd "$(dirname "$0")"

ROOT="$(pwd)"
LOGDIR="$ROOT/logs"
mkdir -p "$LOGDIR"

export PYTHONPATH="$ROOT/backend"
export PATH="/home/z/.bun/bin:/usr/local/bin:$PATH"

MACHINE="agrce4iuwsiqzatqqkfnsz7era"

echo "==> [1/4] Stopping stale processes (incl. z.ai next dev on :3000)"
pkill -f "uvicorn app.main:app" 2>/dev/null
pkill -f "cdp-proxy/index.ts" 2>/dev/null
pkill -f "next dev" 2>/dev/null
pkill -f "vite" 2>/dev/null
sleep 1

echo "==> [2/4] cdp-proxy :3010 (upstream CDP in InstaBox)"
( cd "$ROOT/mini-services/cdp-proxy" \
  && CDP_UPSTREAM="https://9222-${MACHINE}.instabox.tech" PORT=3010 \
     setsid nohup bun --hot index.ts > "$LOGDIR/cdp-proxy.log" 2>&1 & )

echo "==> [3/4] Backend FastAPI :8000"
( cd "$ROOT/backend" \
  && PYTHONPATH="$ROOT/backend" setsid nohup .venv/bin/python -m uvicorn app.main:app \
       --host 0.0.0.0 --port 8000 > "$LOGDIR/backend.log" 2>&1 & )

echo "==> [4/4] Frontend Vite :3000 (proxies /api -> :8000)"
( cd "$ROOT/frontend" \
  && BACKEND_URL="http://localhost:8000" setsid nohup bun run dev > "$LOGDIR/frontend.log" 2>&1 & )

echo "-- Waiting for health..."
for i in $(seq 1 45); do
  if curl -sf http://localhost:8000/docs > /dev/null 2>&1; then
    echo "   backend OK after ${i}s"
    break
  fi
  sleep 1
done
for i in $(seq 1 45); do
  if curl -sf http://localhost:3000/ > /dev/null 2>&1; then
    echo "   frontend OK after ${i}s"
    break
  fi
  sleep 1
done

echo "-- Done. Logs in $LOGDIR/"
echo "   backend :8000 -> $LOGDIR/backend.log"
echo "   frontend:3000 -> $LOGDIR/frontend.log"
echo "   cdp-proxy:3010 -> $LOGDIR/cdp-proxy.log"

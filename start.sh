#!/bin/bash
# AI Manus — startup script (z.ai sandbox build)
#
# ARCHITECTURE (backend lives on InstaBox, survives z.ai resets):
#   FastAPI backend  : InstaBox machine (supervisor: manus-backend), public via
#                      https://9222-agrce4iuwsiqzatqqkfnsz7era.instabox.tech
#                      (instabox gateway publishes port 9222; CDP is internal 8222,
#                       VNC via 6901, local Redis on 127.0.0.1:6379 for sessions)
#   Frontend (Vite)  : z.ai :3000, proxies /api (incl. WS) -> InstaBox backend
#
# Optional fallback: START_LOCAL_BACKEND=1 bash start.sh
#   runs a local uvicorn on :8000 (with cdp-proxy :3010) and proxies to it.
set -u
cd "$(dirname "$0")"

ROOT="$(pwd)"
LOGDIR="$ROOT/logs"
mkdir -p "$LOGDIR"

export PYTHONPATH="$ROOT/backend"
export PATH="/home/z/.bun/bin:/usr/local/bin:$PATH"

MACHINE="agrce4iuwsiqzatqqkfnsz7era"
BACKEND_PUBLIC="https://9222-${MACHINE}.instabox.tech"

START_LOCAL="${START_LOCAL_BACKEND:-0}"

echo "==> [1/4] Stopping stale processes"
pkill -f "uvicorn app.main:app" 2>/dev/null
pkill -f "cdp-proxy/index.ts" 2>/dev/null
pkill -f "vite" 2>/dev/null
sleep 1

if [ "$START_LOCAL" = "1" ]; then
  echo "==> [2/4] cdp-proxy :3010 (upstream CDP in InstaBox)"
  ( cd "$ROOT/mini-services/cdp-proxy" \
    && CDP_UPSTREAM="https://9222-${MACHINE}.instabox.tech" PORT=3010 \
       setsid nohup bun --hot index.ts > "$LOGDIR/cdp-proxy.log" 2>&1 & )

  echo "==> [3/4] LOCAL backend FastAPI :8000 (fallback mode)"
  ( cd "$ROOT/backend" \
    && PYTHONPATH="$ROOT/backend" setsid nohup .venv/bin/python -m uvicorn app.main:app \
         --host 0.0.0.0 --port 8000 > "$LOGDIR/backend.log" 2>&1 & )
  BACKEND_TARGET="http://localhost:8000"
else
  echo "==> [2-3/4] Backend = InstaBox (supervisor-managed) - $BACKEND_PUBLIC"
  curl -s -o /dev/null -m 10 "$BACKEND_PUBLIC/docs" \
    && echo "    instabox backend reachable" \
    || echo "    WARNING: instabox backend not reachable yet"
  BACKEND_TARGET="$BACKEND_PUBLIC"
fi

echo "==> [4/4] Frontend Vite :3000 (proxies /api -> $BACKEND_TARGET)"
( cd "$ROOT/frontend" \
  && BACKEND_URL="$BACKEND_TARGET" setsid nohup bun run dev > "$LOGDIR/frontend.log" 2>&1 & )

echo "-- Waiting for health..."
if [ "$START_LOCAL" = "1" ]; then
  for i in $(seq 1 45); do
    if curl -sf http://localhost:8000/docs > /dev/null 2>&1; then
      echo "   backend OK after ${i}s"
      break
    fi
    sleep 1
  done
fi
for i in $(seq 1 45); do
  if curl -sf http://localhost:3000/ > /dev/null 2>&1; then
    echo "   frontend OK after ${i}s"
    break
  fi
  sleep 1
done

echo "-- Done. Logs in $LOGDIR/"
if [ "$START_LOCAL" = "1" ]; then
  echo "   backend :8000 -> $LOGDIR/backend.log"
  echo "   cdp-proxy:3010 -> $LOGDIR/cdp-proxy.log"
fi
echo "   frontend:3000 -> $LOGDIR/frontend.log"

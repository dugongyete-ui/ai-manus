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
#   DEFAULT frontend mode is PRODUCTION PREVIEW (`vite preview` serving dist/).
#   The public preview URL sits behind an Aliyun WAF that 403s the burst of
#   unbundled module requests Vite dev mode produces -> blank white page.
#   Production bundles load in a handful of requests and never trip the WAF.
#   Use DEV=1 ./start.sh only for temporary debugging, never for the public URL.
#
# Optional fallback: START_LOCAL_BACKEND=1 bash start.sh
#   runs a local uvicorn on :8000 (with cdp-proxy :3010) and proxies to it.
set -u
cd "$(dirname "$0")"

ROOT="$(pwd)"
LOGDIR="$ROOT/logs"
mkdir -p "$LOGDIR"

export PYTHONPATH="$ROOT/backend"

MACHINE="agrce4iuwsiqzatqqkfnsz7era"
BACKEND_PUBLIC="https://9222-${MACHINE}.instabox.tech"

START_LOCAL="${START_LOCAL_BACKEND:-0}"
DEV_FRONTEND="${DEV:-0}"

echo "==> [1/5] Stopping stale processes"
pkill -f "uvicorn app.main:app" 2>/dev/null
pkill -f "cdp-proxy/index.ts" 2>/dev/null
pkill -f "vite" 2>/dev/null
# The z.ai platform AUTO-STARTS its own Next.js demo project on :3000
# (`bun run dev` -> `next dev -p 3000` in /home/z/my-project). If it holds
# :3000, `vite preview --strictPort` dies with "Port 3000 is already in use"
# and the public URL silently serves the WRONG app (Next.js HTML). Free the
# port by killing that dev server before starting ours.
if command -v fuser >/dev/null 2>&1; then
  fuser -k 3000/tcp 2>/dev/null || true
else
  for pid in $(ss -tlnp 2>/dev/null | grep ':3000 ' | grep -oP 'pid=\K[0-9]+' | sort -u); do
    kill "$pid" 2>/dev/null || true
  done
fi
pkill -f "next dev" 2>/dev/null
sleep 1

if [ "$START_LOCAL" = "1" ]; then
  echo "==> [2/5] cdp-proxy :3010 (upstream CDP in InstaBox)"
  ( cd "$ROOT/mini-services/cdp-proxy" \
    && CDP_UPSTREAM="https://9222-${MACHINE}.instabox.tech" PORT=3010 \
       setsid nohup bun --hot index.ts > "$LOGDIR/cdp-proxy.log" 2>&1 & )

  echo "==> [3/5] LOCAL backend FastAPI :8000 (fallback mode)"
  ( cd "$ROOT/backend" \
    && PYTHONPATH="$ROOT/backend" setsid nohup .venv/bin/python -m uvicorn app.main:app \
         --host 0.0.0.0 --port 8000 > "$LOGDIR/backend.log" 2>&1 & )
  BACKEND_TARGET="http://localhost:8000"
else
  echo "==> [2-3/5] Backend = InstaBox (supervisor-managed) - $BACKEND_PUBLIC"
  curl -s -o /dev/null -m 10 "$BACKEND_PUBLIC/docs" \
    && echo "    instabox backend reachable" \
    || echo "    WARNING: instabox backend not reachable yet"
  BACKEND_TARGET="$BACKEND_PUBLIC"
fi

if [ "$DEV_FRONTEND" = "1" ]; then
  echo "==> [4/5] Frontend Vite DEV :3000 (debug only — WAF may 403 module bursts)"
  ( cd "$ROOT/frontend" \
    && BACKEND_URL="$BACKEND_TARGET" setsid nohup bun run dev > "$LOGDIR/frontend.log" 2>&1 & )
else
  echo "==> [4/5] Building frontend (production) & serving via vite preview :3000"
  ( cd "$ROOT/frontend" && bun run build > "$LOGDIR/build.log" 2>&1 ) \
    || echo "    WARNING: build failed — check logs/build.log"
  ( cd "$ROOT/frontend" \
    && BACKEND_URL="$BACKEND_TARGET" setsid nohup bun run preview \
         --host 0.0.0.0 --port 3000 --strictPort > "$LOGDIR/frontend.log" 2>&1 & )
fi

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
# Guard against the wrong app on :3000 (platform Next.js demo) — if the
# response is Next.js HTML instead of our Vue index.html, start preview again.
if ! curl -sf http://localhost:3000/ 2>/dev/null | grep -q 'id="app"'; then
  echo "   WARNING: :3000 is not serving our app — retrying vite preview"
  ( cd "$ROOT/frontend" \
    && BACKEND_URL="$BACKEND_TARGET" setsid nohup bun run preview \
         --host 0.0.0.0 --port 3000 --strictPort > "$LOGDIR/frontend.log" 2>&1 & )
  sleep 3
fi

echo "-- Done. Logs in $LOGDIR/"
if [ "$START_LOCAL" = "1" ]; then
  echo "   backend :8000 -> $LOGDIR/backend.log"
  echo "   cdp-proxy:3010 -> $LOGDIR/cdp-proxy.log"
fi
echo "   frontend:3000 -> $LOGDIR/frontend.log"
echo "   build         -> $LOGDIR/build.log"

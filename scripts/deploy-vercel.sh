#!/bin/bash
# ============================================================
# Deploy AI Manus frontend to Vercel (backend stays on InstaBox)
#
# Architecture:
#   Frontend (Vue/Vite SPA)  -> Vercel (this deploy)
#   Backend (FastAPI)        -> InstaBox, public at
#                               https://9222-agrce4iuwsiqzatqqkfnsz7era.instabox.tech
#   Browser calls API/WS     -> absolute InstaBox URL (CORS enabled,
#                               WS auth via ?token= fallback)
#
# Usage:
#   bash scripts/deploy-vercel.sh              # needs `vercel login` first
#   VERCEL_TOKEN=xxxx bash scripts/deploy-vercel.sh [--prod]
#
# What it does:
#   1. Builds the frontend with VITE_API_URL pointing to InstaBox
#   2. Deploys via Vercel CLI (framework preset: vite, SPA rewrite
#      from frontend/vercel.json)
# ============================================================
set -eu
cd "$(dirname "$0")/../frontend"

MACHINE="agrce4iuwsiqzatqqkfnsz7era"
BACKEND_PUBLIC="https://9222-${MACHINE}.instabox.tech"

if ! command -v vercel >/dev/null 2>&1; then
  echo "==> Installing vercel CLI"
  npm install -g vercel >/dev/null 2>&1 || npm install -g vercel
fi

VITE_API_URL="$BACKEND_PUBLIC" bun run build

# Deploy from the REPO ROOT: the dzeck-ai Vercel project has Root Directory
# "frontend", so uploading the repo root lets Vercel find it. Deploying from
# inside frontend/ targets the wrong project ("frontend") and fails.
cd "$(dirname "$0")/.."
mkdir -p .vercel
cat > .vercel/project.json <<'VJSON'
{"projectId":"prj_GNTxqpEUyXsrWZibtQuAdwnJQs24","orgId":"team_xjtCf8k0M6fEGpsR6L3jRASc","projectName":"dzeck-ai"}
VJSON

echo "==> Deploying to Vercel (VITE_API_URL=${VITE_API_URL:-$BACKEND_PUBLIC})"
if [ -n "${VERCEL_TOKEN:-}" ]; then
  if [ "${1:-}" = "--prod" ]; then
    vercel --prod --token "$VERCEL_TOKEN" --yes
  else
    vercel --token "$VERCEL_TOKEN" --yes
  fi
else
  # interactive: requires a one-time `vercel login`
  if [ "${1:-}" = "--prod" ]; then
    vercel --prod --yes
  else
    vercel --yes
  fi
fi

echo ""
echo "DONE. After first deploy, set the env var in the Vercel dashboard:"
echo "  VITE_API_URL = $BACKEND_PUBLIC"
echo "and redeploy (env vars only apply at build time)."

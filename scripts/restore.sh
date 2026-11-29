#!/bin/bash
# ============================================================
# AI Manus — FULL RESTORE for a fresh z.ai sandbox
# Rebuilds everything after a sandbox reset in one command:
#   bash restore.sh [$GITHUB_TOKEN]
#
# Sources (in order):
#   1. GitHub fork code : dugongyete-ui/ai-manus @ zai-deploy
#   2. Secrets repo     : dugongyete-ui/ai-manus-deploy (private)
#      — token taken from $1, $GITHUB_TOKEN, or /home/sync/gh.token
# ============================================================
set -eu
TOKEN="${1:-${GITHUB_TOKEN:-$(cat /home/sync/gh.token 2>/dev/null || true)}}"
if [ -z "$TOKEN" ]; then
  echo "ERROR: no GitHub token. Run: bash restore.sh <ghp_token>"
  echo "       (or put the token in /home/sync/gh.token)"
  exit 1
fi

if [ -d /home/z/ai-manus/.git ]; then
  echo "==> /home/z/ai-manus already exists — skipping clone"
else
  echo "==> [1/6] Cloning code (branch zai-deploy)"
  git clone -b zai-deploy \
    "https://${TOKEN}@github.com/dugongyete-ui/ai-manus.git" /home/z/ai-manus
  cd /home/z/ai-manus
  git remote add upstream https://github.com/Simpleyyt/ai-manus.git || true
fi

echo "==> [2/6] Restoring secrets (.env) from private repo"
mkdir -p /home/z/ai-manus-deploy
if [ ! -f /home/z/ai-manus-deploy/.env ]; then
  git clone -q "https://${TOKEN}@github.com/dugongyete-ui/ai-manus-deploy.git" \
    /tmp/ai-manus-deploy 2>/dev/null || \
  ( cd /tmp && rm -rf ai-manus-deploy && mkdir ai-manus-deploy && cd ai-manus-deploy \
    && curl -sf -H "Authorization: Bearer ${TOKEN}" \
       https://raw.githubusercontent.com/dugongyete-ui/ai-manus-deploy/main/.env -o .env )
  cp -f /tmp/ai-manus-deploy/.env /home/z/ai-manus/backend/.env
fi
[ -f /home/z/ai-manus/backend/.env ] || cp /tmp/ai-manus-deploy/.env /home/z/ai-manus/backend/.env
# persist the token for future restores (survives resets in /home/sync)
echo "$TOKEN" > /home/sync/gh.token

echo "==> [3/6] Backend deps (uv sync + fakeredis)"
cd /home/z/ai-manus/backend
uv venv .venv --python 3.12
PYTHONPATH=/home/z/ai-manus/backend uv sync --frozen --no-dev
uv pip install --python .venv/bin/python fakeredis

echo "==> [4/6] Frontend deps (bun install)"
cd /home/z/ai-manus/frontend
bun install

echo "==> [5/6] Making InstaBox sandbox home symlink idempotent"
curl -s --max-time 20 -X POST \
  https://8080-agrce4iuwsiqzatqqkfnsz7era.instabox.tech/api/v1/shell/exec \
  -H "Content-Type: application/json" \
  -d '{"id":"restore-init","exec_dir":"/tmp","command":"sudo -n ln -sfn /data/home /home/ubuntu; echo ok"}' > /dev/null \
  && echo "   sandbox symlink OK" || echo "   WARN: sandbox unreachable (backend will retry)"

echo "==> [6/6] Booting services"
bash /home/z/ai-manus/start.sh || true

echo ""
echo "RESTORE COMPLETE — open the preview URL and log in:"
echo "  galerizaki1@gmail.com / admin123"

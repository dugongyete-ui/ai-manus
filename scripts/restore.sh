#!/bin/bash
# Restore AI Manus into a FRESH z.ai sandbox (after sandbox reset/replace).
#
# Everything important lives outside the sandbox already:
#   - Code       -> GitHub fork (dugongyete-ui/ai-manus, branch custom/instabox)
#   - Secrets    -> secret GitHub gist (created by scripts/backup-env.sh)
#   - Data       -> MongoDB Atlas (cloud), Redis Cloud (cloud), InstaBox VM (external)
#
# Usage on a brand-new sandbox:
#   bash scripts/restore.sh
#
# Prerequisites: git, python3, node/bun (preinstalled in z.ai sandbox).
# The GitHub token can come from GH_TOKEN env, or you can simply re-add the
# origin remote with the token manually when prompted.

set -euo pipefail

INSTALL_DIR="/home/z/ai-manus"
BRANCH="custom/instabox"
GIST_CACHE="$INSTALL_DIR/.gist-id"

log() { echo -e "\033[1;36m[restore]\033[0m $*"; }

# ---------------------------------------------------------------------------
# 1. Code
# ---------------------------------------------------------------------------
if [ -d "$INSTALL_DIR/.git" ]; then
  log "Repo already present at $INSTALL_DIR - pulling latest $BRANCH"
  git -C "$INSTALL_DIR" fetch origin "$BRANCH" || true
  git -C "$INSTALL_DIR" checkout "$BRANCH" 2>/dev/null || true
  git -C "$INSTALL_DIR" pull origin "$BRANCH" || true
else
  log "Cloning $BRANCH into $INSTALL_DIR"
  if [ -n "${GH_TOKEN:-}" ]; then
    git clone --branch "$BRANCH" \
      "https://dugongyete-ui:${GH_TOKEN}@github.com/dugongyete-ui/ai-manus.git" \
      "$INSTALL_DIR"
  else
    read -rp "GitHub token (ghp_...): " TOKEN
    git clone --branch "$BRANCH" \
      "https://dugongyete-ui:${TOKEN}@github.com/dugongyete-ui/ai-manus.git" \
      "$INSTALL_DIR"
  fi
  git -C "$INSTALL_DIR" remote add upstream https://github.com/Simpleyyt/ai-manus.git 2>/dev/null || true
fi

# ---------------------------------------------------------------------------
# 2. Secrets (.env from the secret gist)
# ---------------------------------------------------------------------------
if [ -f "$INSTALL_DIR/backend/.env" ]; then
  log "backend/.env already exists - keeping it"
else
  TOKEN=""
  if [ -n "${GH_TOKEN:-}" ]; then
    TOKEN="$GH_TOKEN"
  elif [ -d "$INSTALL_DIR/.git" ]; then
    TOKEN=$(git -C "$INSTALL_DIR" config --get remote.origin.url \
      | sed -nE 's|https://[^:]+:([^@]+)@.*|\1|p')
  fi
  GIST_ID=""
  if [ -f "$GIST_CACHE" ]; then
    GIST_ID=$(cat "$GIST_CACHE")
  elif [ -n "$TOKEN" ]; then
    # .gist-id cache died with the old sandbox: find the backup gist by
    # description (the id itself is never committed - it would expose the URL).
    log "Looking up backup gist by description"
    GIST_ID=$(curl -sS -H "Authorization: token $TOKEN" \
      "https://api.github.com/gists?per_page=100" \
      | python3 -c "
import json, sys
for g in json.load(sys.stdin):
    if 'ai-manus-env-backup' in (g.get('description') or ''):
        print(g['id']); break
")
  fi
  if [ -n "$GIST_ID" ]; then
    log "Fetching .env from secret gist $GIST_ID"
    mkdir -p "$INSTALL_DIR/backend"
    curl -sS -H "Authorization: token ${TOKEN}" \
      "https://api.github.com/gists/$GIST_ID" \
      | python3 -c "
import json, sys, pathlib
g = json.load(sys.stdin)
for name, f in (g.get('files') or {}).items():
    target = name.replace('_', '/')
    if target.endswith('/.env'):
        path = pathlib.Path('$INSTALL_DIR') / target
        path.write_text(f['content'])
        print('restored', path)
"
    echo "$GIST_ID" > "$GIST_CACHE"
  else
    log "WARNING: could not locate the backup gist - restore backend/.env manually"
    log "(re-run scripts/backup-env.sh on a working machine, or paste the gist id)"
  fi
fi

# ---------------------------------------------------------------------------
# 3. Backend: venv + deps
# ---------------------------------------------------------------------------
cd "$INSTALL_DIR/backend"
if [ ! -x ".venv/bin/python" ]; then
  log "Creating backend venv"
  python3 -m venv .venv
fi
log "Installing backend dependencies (pip install -e .)"
.venv/bin/pip install -q --upgrade pip
.venv/bin/pip install -q -e .

# ---------------------------------------------------------------------------
# 4. Frontend: node deps
# ---------------------------------------------------------------------------
cd "$INSTALL_DIR/frontend"
if [ ! -d "node_modules" ]; then
  log "Installing frontend dependencies"
  if command -v bun >/dev/null 2>&1; then bun install; else npm install; fi
fi

# ---------------------------------------------------------------------------
# 5. Start everything
# ---------------------------------------------------------------------------
log "Starting services via start.sh (backend :8000, frontend :3000, cdp-proxy :3010)"
bash "$INSTALL_DIR/start.sh"

log "DONE. Wait ~10s, then check:"
log "  curl -s -o /dev/null -w '%{http_code}' http://localhost:3000/login"
log "Open the z.ai preview URL and log in with your existing credentials"
log "(passwords live in MongoDB Atlas - they survive sandbox resets)."

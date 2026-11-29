#!/bin/bash
# ============================================================
# AI Manus — BACKUP snapshot to /home/sync (survives sandbox resets)
# Run anytime after important changes:
#   bash backup.sh
# Saves: git bundle (all branches), .env, this script's repo copies
# ============================================================
set -eu
ROOT="/home/z/ai-manus"
DEST="/home/sync/ai-manus-backup"
STAMP="$(date +%Y%m%d-%H%M%S)"
mkdir -p "$DEST"

echo "==> git bundle (all branches -> $DEST/repo-$STAMP.bundle)"
git -C "$ROOT" bundle create "$DEST/repo-$STAMP.bundle" --all

echo "==> config (.env -> $DEST/env-$STAMP.b64)"
base64 < "$ROOT/backend/.env" > "$DEST/env-$STAMP.b64"

echo "==> prune old snapshots (keep last 10 bundles/envs)"
ls -1t "$DEST"/repo-*.bundle 2>/dev/null | tail -n +11 | xargs -r rm -f
ls -1t "$DEST"/env-*.b64 2>/dev/null | tail -n +11 | xargs -r rm -f

echo "BACKUP DONE -> $DEST"
ls -lh "$DEST" | tail -5

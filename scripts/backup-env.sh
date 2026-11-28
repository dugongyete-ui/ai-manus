#!/bin/bash
# Backup AI Manus secrets (.env) to a SECRET GitHub gist.
#
# The fork repo (dugongyete-ui/ai-manus) is PUBLIC, so credentials must never
# be committed there. This script stores backend/.env in a secret gist that
# only token holders can find (secret gists are unlisted, URL-guarded).
#
# Usage:
#   bash scripts/backup-env.sh            # create-or-update the gist
#   GH_TOKEN=ghp_xxx bash scripts/backup-env.sh
#
# The gist id is cached in .gist-id so every run updates the SAME gist.
# scripts/restore.sh reads the same file after a sandbox reset.

set -euo pipefail

REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
GIST_CACHE="$REPO_DIR/.gist-id"
GIST_NAME="ai-manus-env-backup"

# Resolve token: GH_TOKEN env > git remote origin URL
if [ -n "${GH_TOKEN:-}" ]; then
  TOKEN="$GH_TOKEN"
else
  TOKEN=$(git -C "$REPO_DIR" config --get remote.origin.url 2>/dev/null \
    | sed -nE 's|https://[^:]+:([^@]+)@.*|\1|p')
fi
if [ -z "${TOKEN:-}" ]; then
  echo "ERROR: no GitHub token. Export GH_TOKEN or keep origin remote with token." >&2
  exit 1
fi

api() { curl -sS -H "Authorization: token $TOKEN" -H "Accept: application/vnd.github+json" "$@"; }

# Files that carry environment-specific secrets/config
BACKUP_FILES=(backend/.env)
for f in frontend/.env mini-services/cdp-proxy/.env; do
  [ -f "$REPO_DIR/$f" ] && BACKUP_FILES+=("$f")
done

# Build gist file JSON payload
FILES_JSON="{"
for f in "${BACKUP_FILES[@]}"; do
  content=$(python3 - "$REPO_DIR/$f" <<'PY'
import json, sys
print(json.dumps(open(sys.argv[1]).read()))
PY
)
  fname=$(echo "$f" | tr '/' '_')
  FILES_JSON+="\"$fname\": {\"content\": $content},"
done
FILES_JSON="${FILES_JSON%,}}"

GIST_ID=""
[ -f "$GIST_CACHE" ] && GIST_ID=$(cat "$GIST_CACHE")

if [ -n "$GIST_ID" ]; then
  HTTP=$(api -o /dev/null -w "%{http_code}" "https://api.github.com/gists/$GIST_ID")
  if [ "$HTTP" != "200" ]; then
    echo "Cached gist $GIST_ID no longer accessible (HTTP $HTTP) - creating a new one"
    GIST_ID=""
  fi
fi

if [ -z "$GIST_ID" ]; then
  RESP=$(api -X POST "https://api.github.com/gists" \
    -d "{\"description\": \"$GIST_NAME (DO NOT SHARE - contains credentials)\", \"public\": false, \"files\": $FILES_JSON}")
  GIST_ID=$(echo "$RESP" | python3 -c "import json,sys; print(json.load(sys.stdin).get('id',''))")
  if [ -z "$GIST_ID" ]; then
    echo "ERROR: gist creation failed:" >&2
    echo "$RESP" | head -c 500 >&2
    exit 1
  fi
  echo "$GIST_ID" > "$GIST_CACHE"
  echo "Created secret gist $GIST_ID"
else
  api -X PATCH "https://api.github.com/gists/$GIST_ID" -d "{\"files\": $FILES_JSON}" > /dev/null
  echo "Updated secret gist $GIST_ID"
fi

echo "Backup complete: ${BACKUP_FILES[*]}"
echo "Gist URL: https://gist.github.com/dugongyete-ui/$GIST_ID"

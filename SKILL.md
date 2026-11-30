# SKILL — AI Manus on z.ai Sandbox (Operations Playbook)

> **Audience**: AI agent (future sessions) operating the `ai-manus` project inside a
> z.ai cloud sandbox. Read this ENTIRE file before acting. It encodes every lesson
> learned the hard way, so you do not repeat the failures.

---

## 0. WHEN TO USE THIS SKILL (trigger conditions)

Use this playbook when ANY of these happen:

- The public preview URL returns **404 / blank white page**.
- A fresh z.ai sandbox was created and `/home/z/ai-manus` is **missing** (must re-clone).
- Backend (`:8000` local or InstaBox `:9222`) or frontend (`:3000`) is down.
- User asks to "restart", "restore", "deploy ulang", "clone ulang", or reports the app is dead.
- You made code/config changes and need to persist them (they die with the sandbox!).

**Golden rule of verification**: NEVER trust localhost. The user can only see the
PUBLIC preview URL. All end-to-end verification MUST go through the public URL
with a real browser (agent-browser), not curl alone.

---

## 1. ARCHITECTURE (mental model — memorize this)

```
User browser
   │
   ▼
PUBLIC PREVIEW URL (z.ai gateway + Aliyun WAF in front)
https://preview-chat-c559b539-ae79-463b-9f2e-1960f25a4b38.space-z.ai
   │
   ▼ (gateway forwards to z.ai port 3000)
FRONTEND: Vue 3 SPA (PRODUCTION BUILD served by `vite preview`)  @ z.ai :3000
   │        proxies /api/* and /ws/* to BACKEND_URL (env var at startup)
   │        (vite.config.ts reads process.env.BACKEND_URL for server.proxy AND preview.proxy)
   │        ⚠️ NEVER serve the public URL from `vite dev` — see pitfall §4.10
   ▼
BACKEND: FastAPI  @ InstaBox machine :9222  (NOT on z.ai!)
https://9222-agrce4iuwsiqzatqqkfnsz7era.instabox.tech
   │
   ├──► MongoDB Atlas (users, sessions, messages)  [external]
   ├──► NVIDIA NIM LLM  (nemotron-3.5-lightning-30b-a3b)  [external]
   ├──► Tavily search  [external]
   └──► SANDBOX (tools: browser/shell) = manus-sandbox app @ InstaBox :8080
            https://8080-agrce4iuwsiqzatqqkfnsz7era.instabox.tech
            ├── Chromium (CDP internal :8222, Xvfb :99)
            ├── VNC :6901 (user desktop, noVNC web)
            └── Redis 127.0.0.1:6379 (InstaBox-local, for task queue/sessions)
```

Key facts:
- **The backend does NOT run on z.ai by default.** It runs on the InstaBox machine,
  managed by supervisord, with code+venv in `/data` (persistent). z.ai only serves
  the Vite dev server on :3000 which proxies `/api` to InstaBox.
- **Local backend on z.ai :8000 is a FALLBACK mode only** (`START_LOCAL_BACKEND=1 bash start.sh`).
- **TaskMode.CHAT (Lite)** = single LLM call, NO sandbox needed.
  **TaskMode.AGENT** = creates/uses InstaBox sandbox (browser, shell, files).
- `/data` on InstaBox **survives everything**; `/home/z` on z.ai **dies on sandbox reset**.
- `/home/sync` on z.ai **also survives resets** — this is where restore scripts live.

---

## 2. CREDENTIALS & ENDPOINTS (single source of truth)

| What | Value |
|---|---|
| Public preview URL | `https://preview-chat-c559b539-ae79-463b-9f2e-1960f25a4b38.space-z.ai` |
| Test login | `galerizaki1@gmail.com` / `admin123` |
| Frontend (z.ai) | `:3000` Vite (dev), `npm run dev` / `bun run dev` |
| Backend public (InstaBox) | `https://9222-agrce4iuwsiqzatqqkfnsz7era.instabox.tech` |
| Sandbox API (InstaBox) | `https://8080-agrce4iuwsiqzatqqkfnsz7era.instabox.tech` |
| InstaBox key | `bk_qbqey7idfqw6ozpmqsytgvz6ynxo5inrkjmffs7dchj4fgmtcthq` |
| InstaBox machine | `m_agrce4iuwsiqzatqqkfnsz7era` (id: `agrce4iuwsiqzatqqkfnsz7era`) |
| VNC (InstaBox) | `https://6901-agrce4iuwsiqzatqqkfnsz7era.instabox.tech` |
| NVIDIA NIM base | `https://integrate.api.nvidia.com/v1` |
| NVIDIA NIM key | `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` |
| NVIDIA NIM model | `nvidia/nemotron-3.5-lightning-30b-a3b` |
| MongoDB Atlas (see §4.1 for URI!) | user `galerizaki_db_user`, db `manus`, cluster `cluster0.vmiek8b.mongodb.net` |
| Tavily key | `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` |
| GitHub token | stored in `/home/sync/gh.token` (also on record; rotate if leaked) |
| Code repo (origin) | `dugongyete-ui/ai-manus.git`, branch `zai-deploy` |
| Upstream | `Simpleyyt/ai-manus.git` |
| Secrets repo (.env) | `dugongyete-ui/ai-manus-deploy.git` (private, contains backend/.env) |
| RedisLabs | `redis-14320.c334.asia-southeast2-1.gce.cloud.redislabs.com:14320` — **PAUSED, no free tier. fakeredis fallback is the accepted state.** |

Env vars that matter (backend/.env): `SANDBOX_ADDRESS`, `SANDBOX_CDP_URL=ws://localhost:3010`,
`SANDBOX_VNC_URL=wss://6901-....instabox.tech`, `MONGODB_URI`, `NVIDIA_*`, `TAVILY_API_KEY`,
`LLM_DISABLE_THINKING=true` (nemotron thinking off — measured tool-call turn 1.58s → 0.66s;
gated to nemotron models only, set on InstaBox backend .env too, 2026-11-30).

---

## 3. THE FLOW — fresh z.ai sandbox bootstrap (do IN THIS ORDER)

### Step 0 — Diagnose current state (always start here)
```bash
ls /home/z/ai-manus              # does the project exist?
ls /home/sync                    # restore assets present?
ps aux | grep -E "vite|uvicorn" | grep -v grep
curl -s -o /dev/null -w "%{http_code}" http://localhost:3000/     # frontend
curl -s -o /dev/null -w "%{http_code}" -m 15 https://9222-agrce4iuwsiqzatqqkfnsz7era.instabox.tech/docs   # backend
```
Decision tree:
- Project missing → **Step 1** (restore)
- Project exists, InstaBox backend 200 → run `bash /home/z/ai-manus/start.sh`, go to **Step 3**
- Project exists, InstaBox backend dead → revive InstaBox first (§5), then start.sh
- Everything looks up but user still sees blank → **Step 4** (verify hard) and §4 pitfalls

### Step 1 — Restore the project (re-clone after reset)
```bash
bash /home/sync/restore.sh "$(cat /home/sync/gh.token)"
```
This script (already battle-tested) will: clone fork branch `zai-deploy` →
fetch `.env` from secrets repo → `uv venv` + `uv sync` backend deps + fakeredis →
`bun install` frontend → symlink InstaBox /data home → boot via start.sh.
If `/home/sync` itself is empty (worst case), rebuild it from §6 below.

### Step 2 — Start services
```bash
bash /home/z/ai-manus/start.sh        # builds frontend + `vite preview` :3000 -> InstaBox backend
# debug only (temporary, never leave serving the public URL):
DEV=1 bash /home/z/ai-manus/start.sh
# fallback (only if InstaBox backend is dead and you need it NOW):
START_LOCAL_BACKEND=1 bash /home/z/ai-manus/start.sh
```
start.sh rebuilds `dist/` every run (20s). If you only changed backend/instabox
side and want to skip the rebuild, start the preview manually:
```bash
python3 scripts/daemon_start.py --name frontend --cmd /usr/local/bin/bun \
  --cwd /home/z/ai-manus/frontend --log /home/z/ai-manus/logs/frontend.log \
  --env BACKEND_URL=https://9222-agrce4iuwsiqzatqqkfnsz7era.instabox.tech \
  -- run preview --host 0.0.0.0 --port 3000 --strictPort
```
**CRITICAL — background process pitfall**: the interactive shell tool KILLS
child processes spawned with plain `&` when the tool call ends. `setsid nohup ... &`
works *most* of the time but is not guaranteed. The RELIABLE way for one-off
manual starts is the double-fork daemon:
```bash
python3 /home/z/ai-manus/scripts/daemon_start.py --name backend \
  --cmd /home/z/ai-manus/backend/.venv/bin/uvicorn --cwd /home/z/ai-manus/backend \
  --log /home/z/ai-manus/logs/backend.log --env PYTHONPATH=/home/z/ai-manus/backend \
  -- app.main:app --host 0.0.0.0 --port 8000
```
If a service "dies silently with no log output" — that's the shell tool reaping it.
Re-launch via daemon_start.py. It is NOT a code bug.

### Step 3 — Smoke-test (curl, still local)
```bash
curl -s -o /dev/null -w "%{http_code}" http://localhost:3000/                        # 200
curl -s -o /dev/null -w "%{http_code}" http://localhost:3000/api/v1/auth/status      # 200 (proxy works)
curl -s http://localhost:8000/openapi.json | head -c 200                             # only in local-backend mode
```
Logs live in `/home/z/ai-manus/logs/` (`backend.log`, `frontend.log`, `cdp-proxy.log`).

### Step 4 — Verify via PUBLIC URL with a real browser (MANDATORY, this is "done")
CRITICAL: also test **reload 3x** at the deep-link `/chat/<session_id>` — that is
the exact scenario that produced the historical blank pages (§4.10).
```bash
agent-browser open "https://preview-chat-c559b539-ae79-463b-9f2e-1960f25a4b38.space-z.ai/login"
agent-browser wait --load networkidle --timeout 20000
agent-browser snapshot -i          # find email/password fields
agent-browser fill @e<email> "galerizaki1@gmail.com"
agent-browser fill @e<pass>  "admin123"
agent-browser click @e<login>      # then wait, screenshot
agent-browser screenshot /home/z/ai-manus/logs/verify.png   # and READ the image
```
Definition of done (ALL must hold):
- [ ] Login page renders (screenshot shows form, not white)
- [ ] After login: toast "Login successful", sidebar with task history loads (MongoDB OK)
- [ ] Opening an existing chat shows messages
- [ ] **Reload `/chat/<session_id>` 3x in a row → DOM >100KB each time, zero errors**
- [ ] `agent-browser errors` shows no page errors (vite HMR websocket warning = IGNORE, cosmetic §4.3)
- [ ] Public URL works, user confirmed

### Step 5 — Persist changes (NEVER skip)
```bash
cd /home/z/ai-manus
bash backup.sh                                     # snapshot to /home/sync
git add -A && git commit -m "..."
# NOTE: `origin` points to a READ-ONLY backup bundle — pushing there fails.
# The real remote is `github`:
git push github zai-deploy
# if backend/.env changed: also update secrets repo (§6.3)
```

---

## 4. KNOWN PITFALLS & THEIR FIXES (each one already cost us an hour)

### 4.1 MongoDB `mongodb+srv://` HANGS the local backend on z.ai  ⚠️ TOP CAUSE OF BLANK/DEAD APP
z.ai sandbox DNS **does not resolve SRV records**, so `pymongo` with
`mongodb+srv://` blocks forever at startup ("Waiting for application startup").
Fix: use the STANDARD scheme with explicit shard hosts:
```
MONGODB_URI=mongodb://galerizaki_db_user:<PASSWORD>@ac-sygfbaj-shard-00-00.vmiek8b.mongodb.net:27017,ac-sygfbaj-shard-00-01.vmiek8b.mongodb.net:27017,ac-sygfbaj-shard-00-02.vmiek8b.mongodb.net:27017/manus?ssl=true&replicaSet=atlas-oq6yjk-shard-0&authSource=admin&retryWrites=true&w=majority
```
Notes:
- replicaSet name is `atlas-oq6yjk-shard-0` (NOT `ac-sygfbaj-shard-0` — discover via
  `directConnection=true` + `admin.command('hello')` if it ever changes).
- A records resolve fine on z.ai; only SRV is broken.
- InstaBox backend has its own env — unaffected, but keep secrets-repo `.env` on
  the standard scheme anyway (§6.3).
- Diagnostic one-liner: `python3 -c "import socket; print(socket.getaddrinfo('ac-sygfbaj-shard-00-00.vmiek8b.mongodb.net',27017,socket.AF_INET)[0][4])"`

### 4.2 Background processes die silently (shell tool reaping)
See §Step 2. Symptom: startup completes in log, process gone, curl gives `000`,
no traceback. Fix: `scripts/daemon_start.py` (double-fork + setsid + exec).

### 4.3 Vite HMR websocket error in browser console = COSMETIC
`[vite] failed to connect to websocket` behind the preview gateway is expected in
dev mode (HMR only). It does NOT affect the app. Do not chase it. (Production
Vercel builds don't have it at all.)

### 4.4 First screenshot can be blank white (render race)
Screenshot immediately after `open` may capture pre-mount state. Always
`wait --load networkidle` then re-screenshot before concluding "blank page".
If DOM has content (`document.body.innerHTML.length > 1000`) but screenshot is
white → it was the race, take another screenshot.

### 4.5 Redis warning "Redis unavailable - using fakeredis fallback" = NORMAL
RedisLabs is paused (no free tier). Backend falls back to in-memory fakeredis and
retries every 60s. This is the accepted steady state. Do not "fix" it by removing
redis code; if user wants real Redis later, options: Upstash free tier, or
redis-server inside InstaBox /data.

### 4.6 WS 403 on chat websocket
Cross-origin iframe has no cookies — frontend `buildWsUrl()` appends `?token=`.
Already implemented; if you see 403 again, check the token plumbing, not CORS.

### 4.7 Vite preview-domain rejection
`vite.config.ts` has `allowedHosts` for the preview domain. If z.ai changes the
preview hostname pattern, update `allowedHosts` (symptom: "Blocked host" page).

### 4.8 AI output leaking `<think>` or `**markdown**`
Server-side `strip_reasoning()` in
`backend/app/infrastructure/external/llm/langchain_llm.py` handles it. Keep it.

### 4.9 Mobile sidebar line artifact
`SessionSidebar.vue` switches to overlay drawer under 768px (`isMobileViewport`).
Desktop keeps 52px rail. Don't "simplify" this back.

### 4.10 THE blank-white-page root cause: Aliyun WAF vs Vite dev mode  ⚠️ READ THIS FIRST
The public preview domain is fronted by an **Aliyun WAF** (see `acw_tc` set-cookie
on responses). Vite DEV mode serves hundreds of unbundled module requests per
page load (`/src/**/*.vue`, deps, ...). The WAF flags that burst and starts
returning **HTTP 403 (application/json)** for module URLs. Chrome then throws
`TypeError: Failed to fetch dynamically imported module .../src/pages/ChatPage.vue`,
Vue Router dies during navigation, and the user sees a **blank white page**.

Why it's confusing: curl of the same module URL often returns 200 (WAF is
request-pattern based, not per-URL), the login page (few modules) usually works,
and retries sometimes succeed (cooldown) — intermittent, exactly like a "flaky"
app. The broken HMR websocket (§4.3) makes it worse: Vite cannot ask the browser
to reload after re-optimizing deps, so the page stays dead.

**Fix (already implemented — do not regress)**:
- Serve the public URL from the **production build** (`bun run build` → `dist/`)
  via `vite preview` — a bundle is a handful of hashed files, WAF never trips.
- `vite.config.ts` has a `preview` block (host/port/allowedHosts/proxy) mirroring
  `server` — keep it in sync with the `server` block when editing.
- `start.sh` defaults to build+preview; `DEV=1` opt-in for dev mode is debug-only.

Diagnostic signature (how to recognize it in 10 seconds):
```
agent-browser errors
  → TypeError: Failed to fetch dynamically imported module: .../src/pages/ChatPage.vue
curl -sI https://<preview>/src/pages/ChatPage.vue
  → HTTP/2 403, content-type: application/json, set-cookie: acw_tc=...
```
If you ever see this again: you are (back) on dev mode. Switch to preview.

### 4.11 z.ai platform auto-starts its Next.js demo on :3000 ⚠️ (hit 2026-11-29)
A fresh sandbox auto-runs the template project `/home/z/my-project`
(`bun run dev` → `next dev -p 3000`). `vite preview --strictPort` then dies
with "Port 3000 is already in use" and the restore's health check (`curl
:3000`) passes anyway — the public URL silently serves the WRONG app (Next.js
HTML, `/api/*` returns 404 HTML).

Diagnostic signature:
```
curl -s http://localhost:3000/api/v1/auth/status | head -c 120   # Next.js HTML?
curl -s http://localhost:3000/ | grep -c 'id="app"'              # 0 = wrong app (Vue root is id=app)
ps aux | grep 'next dev'                                          # platform demo running
```
Fix: kill the platform dev server (`fuser -k 3000/tcp` + `pkill -f "next dev"`),
then start preview via `scripts/daemon_start.py`. `start.sh` step [1/5] does
this automatically now (plus a post-start guard that re-launches preview if
`id="app"` is missing from the response).

### 4.12 Agent mode behavior (hit 2026-11-30, do not "fix" backwards)
Verified end-to-end on prod: greetings/questions in AGENT mode → planner
returns 0 steps → single direct reply (~9s, 1 LLM call, no tools). Work
requests → plan → tools → verified delivery. Key mechanics (commit
`7577709` + `85b19bc`):
- `ExecutionAgent` must NOT reject `complete_step` for "no work tools" —
  that gate caused fake `echo` commands just to demonstrate tools.
- `PlanActFlow` skips the summarize LLM when a single successful step used
  no work tools (step result IS the final answer).
- Sandbox prewarm (`ensure_sandbox` + MCP + skill sync) runs in BACKGROUND
  from `AgentTaskRunner._start_prewarm()`; the flow awaits readiness only
  before executing work steps. InstaBox down → friendly "reconnecting"
  message + ~90s retry budget → graceful turn end, auto-retry next message.
- `DockerSandbox._request` reconnects once on transport errors; it accepts
  full URLs OR plain paths (call sites pass full URLs — double-prefix was
  `InvalidURL: Invalid port '8080http:'`).
- SHELL OUTPUT VISIBILITY (commit `77380d0`, verified 2026-11-30): InstaBox
  `shell/exec` returns `status:"completed"+output` for fast commands but
  `status:"running",output:null` for long ones, and `shell/wait` returned
  ONLY the return code — the model never saw command output and blind
  re-ran create-next-app 3x + 15 inspection commands. Fix: `ShellToolkit.
  shell_wait` now attaches the latest `output` (success or timeout), and
  `shell_exec` running results explain that one `shell_wait` brings
  code + output. Verified e2e (`scripts/e2e_agent_test.py`): AI chains
  `wc -l && cat`, reads real output (explained `wc -l` = 2 trailing-newline
  nuance), zero duplicate commands. Keep this enrichment — do not revert
  to raw sandbox results.
- Z.AI-STYLE STRUCTURED FULL-STACK FLOW (commit `0f88944`, verified 2026-11-30
  via `scripts/e2e_fullstack_test.py` — 7-phase plan, Express todo app built,
  verified IN BROWSER at localhost:3000, delivered as todo-app.zip):
  - Planner prompt: full-stack signature phase shape (scaffold → implement →
    build&run → BROWSER visual verify → package deliverable); meaningful
    plan titles in user language (`PlanOutput.title` — old versions
    produced generic "Task").
  - Executor prompt: "WEBSITES & FULL-STACK WORK" — server started +
    navigated in browser; shell-only is NOT website verification; deliverable
    format matching (.zip projects, real .pdf/.docx via scripts, summary .md
    research); summarize-time packaging checklist.
  - Attachment sync hardening (`agent_task_runner._sync_file_to_storage`):
    download retry + sibling glob recovery via `/file/find` — sandbox API has
    NO `/file/exists` or `/file/list` endpoints (only read/write/replace/
    search/find/upload/download); a wrong attachment path used to silently
    drop the deliverable.
- **WS PATH GOTCHA (cost 40-min debug)**: chat WS endpoint is
  `/api/v1/ws/chat` (router prefix!), NOT `/ws/chat` — a bare `/ws/chat`
  upgrade 403s ("connection rejected") with NO auth-failed log line, because
  uvicorn's websockets impl rejects unmatched routes before the handler.
  Same for `/api/v1/ws/sessions`. Test scripts must use the prefixed path
  and auth via `?token=` (resolve_ws_user fallback) — Authorization/Cookie
  headers also work.
- Skill sync is fingerprint-cached per user (`_sync_fingerprints`); expect
  "Synced N skill package(s)" only when the skill set actually changed.

---

## 5. INSTABOX OPERATIONS (backend & sandbox machine)

Run shell commands on the InstaBox machine via its sandbox API:
```bash
curl -s -m 20 "https://8080-agrce4iuwsiqzatqqkfnsz7era.instabox.tech/api/v1/shell/exec" \
  -X POST -H "Content-Type: application/json" \
  -d '{"id":"any-session-id","exec_dir":"/data","command":"<shell command>"}'
# response JSON: .data.output
```
Layout on InstaBox (all under persistent `/data`):
- `/data/manus-backend/`   — FastAPI backend code + `.venv`, runs uvicorn :9222
- `/data/manus-sandbox/`   — sandbox app :8080 + `supervisord.conf` + Chromium CDP :8222
- `/data/redis/`           — local redis data
- `/data/home` → symlinked to `/home/ubuntu`
- User-level supervisord manages: xvfb(:99), chromium(CDP :8222), sandbox(:8080),
  backend(:9222), VNC(:6901), redis.

Restart backend on InstaBox (verified 2026-11-30; the manus user-level
supervisord socket is DEAD on the machine — `supervisorctl` refuses
connection, so restart manually; services keep running via nohup):
```bash
# 1. upload changed files via the file API (POST /api/v1/file/write
#    {"file": abs_path, "content": text}) — per-file is safest;
# 2. clear bytecode + restart via the exec API:
find /data/manus-backend/app -name __pycache__ -type d -exec rm -rf {} + 2>/dev/null
kill $(pgrep -f 'uvicorn app.main:app --host 0.0.0.0 --port 9222')
sleep 3
cd /data/manus-backend && PYTHONPATH=/data/manus-backend PYTHONUNBUFFERED=1 \
  setsid nohup /data/manus-backend/.venv/bin/python -m uvicorn app.main:app \
  --host 0.0.0.0 --port 9222 >> /data/manus-backend/logs/backend.log 2>&1 < /dev/null &
# 3. verify: https://9222-...instabox.tech/docs -> 200
```
Sync code to InstaBox backend after code changes (backend there is NOT a git repo):
```bash
# 1. commit+push z.ai changes to the fork first, then on InstaBox (via exec API).
#    ALWAYS cache-bust the tarball URL: GitHub's archive CDN serves a STALE
#    branch snapshot right after a push (cost a silent rollback 2026-11-30).
#    Verify the fetched code actually contains your change before swapping!
curl -sfL -o /data/repo-zai.tar.gz "https://github.com/dugongyete-ui/ai-manus/archive/refs/heads/zai-deploy.tar.gz?cb=$(date +%s)"
rm -rf /data/_newapp && mkdir -p /data/_newapp
tar xzf /data/repo-zai.tar.gz -C /data/_newapp --strip-components=1 ai-manus-zai-deploy/backend/app
# sanity: grep for a symbol you just added, e.g.:
grep -c ask_stream /data/_newapp/backend/app/infrastructure/external/llm/langchain_llm.py
cd /data/manus-backend && cp -a app /tmp/app_backup_$(date +%s) && rm -rf app && mv /data/_newapp/backend/app ./app
find ./app -name __pycache__ -type d -exec rm -rf {} + 2>/dev/null
# supervisor socket is DEAD — restart uvicorn manually:
kill $(pgrep -f 'uvicorn app.main:app --host 0.0.0.0 --port 9222') 2>/dev/null; sleep 3
cd /data/manus-backend && PYTHONPATH=/data/manus-backend PYTHONUNBUFFERED=1 \
  setsid nohup /data/manus-backend/.venv/bin/python -m uvicorn app.main:app \
  --host 0.0.0.0 --port 9222 >> /data/manus-backend/logs/backend.log 2>&1 < /dev/null &
# 2. verify: https://9222-...instabox.tech/docs -> 200
```
Frontend changes never need InstaBox — just rebuild dist on z.ai and restart
`vite preview` (or let start.sh do it). Launch preview with
`setsid nohup bun run preview ... &` from a subshell — a plain `&` dies with
the shell session.

## 5b. STREAMING FIRST RESPONSE (2026-11-30, two-phase planner)

Both modes stream the first reply per chunk via `message_delta` events
(stream-only — never persisted to session.events):
- **Chat mode** (`agent_task_runner._run_chat`): `LangchainLLM.ask_stream`
  streams visible text (reasoning-stripped, 16-char holdback so partial
  `<think>` tags never leak). The agent-mode-gate JSON (bare `{` or ` ``` `
  fence at reply start) is HELD back from the stream and replaced by the
  confirmation card; ordinary fenced code replies stream normally.
- **Agent mode** (`PlannerAgent.create_plan`, two-phase parallel):
  NVIDIA NIM delivers tool-call ARGUMENTS as ONE final chunk (measured:
  852B args in a single chunk at T+2.7s) — tool args can NEVER stream.
  So the visible first reply comes from a separate PLAIN-CONTENT call
  (`ask_stream`, ~0.7s TTFB, dozens of chunks) run IN PARALLEL with the
  forced `create_plan` tool call. The streamed intro text overrides
  `plan.message`, so the final `message` event (same `message_id`) replaces
  the live bubble in place. On any failure the whole thing falls back to
  the blocking single-call planner.

### CONTEXT MEMORY (same date — "seperti tidak ingat konteks" fix)
- Planner memory previously kept assistant(create_plan) WITHOUT its tool
  response → broken pairing → every new message `roll_back()`-ed the prior
  plan: zero context on follow-ups (generic acks, re-search). The plan now
  goes through `BaseAgent.execute`, which persists the tool response; prior
  plans survive across turns (verified in Mongo: [system, user, ai(tc),
  tool, user, ai(tc), tool...]).
- `PlanActFlow._conversation_recap(session)` injects user messages, plan
  outcomes, and delivered results into create_plan + intro prompts
  (`<conversation_so_far>`) so follow-ups build on prior work.
- `BaseAgent.compact_memory` elides old tool results ONLY when over the
  token budget (was: unconditional wipe between steps → executor amnesia).
- Verified e2e on InstaBox (2026-11-30): turn-2 "kirim rangkuman jadi .md"
  produced "Saya akan mengambil ringkasan yang sudah diverifikasi
  sebelumnya..." with NO re-search; turn-1 intro streamed 26 chunks before
  title/plan events.

### WS AUTH NOTE (verified 2026-11-30)
- Backend WS routes live at `/api/v1/ws/chat` (mounted under the API
  prefix). The InstaBox edge gateway maps the frontend's `/ws/chat` →
  backend path, so browsers work; direct probes must use `/api/v1/ws/chat`
  with `?token=` or Bearer. The gateway strips Authorization/query for WS
  upgrades from non-browser clients — browser auth relies on the session
  COOKIE, which the gateway forwards.

## 6. PERSISTENCE MODEL (what survives what)

| Location | Survives z.ai reset? | Contents |
|---|---|---|
| `/home/z/ai-manus` | ❌ NO | working code (restorable from GitHub) |
| `/home/sync` | ✅ YES | `gh.token`, `restore.sh`, `backup.sh`, `ai-manus-backup/` (git bundles + env snapshots, keep 10) |
| InstaBox `/data` | ✅ YES (machine persists) | backend code+venv, sandbox, redis, home |
| GitHub fork `dugongyete-ui/ai-manus` (branch `zai-deploy`) | ✅ forever | canonical code |
| Secrets repo `dugongyete-ui/ai-manus-deploy` | ✅ forever | backend `.env` |

### 6.1 Backup (after ANY meaningful change)
```bash
bash /home/z/ai-manus/backup.sh
```

### 6.2 Disaster recovery (fresh sandbox)
```bash
bash /home/sync/restore.sh "$(cat /home/sync/gh.token)"
```

### 6.3 Updating the secrets-repo `.env` (when backend env changes)
```bash
TOKEN=$(cat /home/sync/gh.token)
rm -rf /tmp/ai-manus-deploy && git clone -q "https://${TOKEN}@github.com/dugongyete-ui/ai-manus-deploy.git" /tmp/ai-manus-deploy
cp /home/z/ai-manus/backend/.env /tmp/ai-manus-deploy/.env
cd /tmp/ai-manus-deploy && git add .env && git commit -m "sync env" && git push
```

---

## 7. PRODUCTION FRONTEND ON VERCEL (backend stays on InstaBox)
- Live URL: **https://dzeck-ai.vercel.app** — belongs to Vercel project
  **`dzeck-ai`** (`prj_GNTxqpEUyXsrWZibtQuAdwnJQs24`). CORRECTED 2026-11-30:
  earlier notes claimed project `dzeck-ai` == `frontend` — wrong. There are
  THREE relevant projects: `dzeck-ai` (the real production site),
  `dzeck` (python-template copy, has dzeck.vercel.app, DO NOT deploy there),
  and `frontend` (a PHANTOM project created by an accidental CLI link in
  `frontend/.vercel/project.json` — deploys there go nowhere visible).
- Deploy (from REPO ROOT, not frontend/):
```bash
cd /home/z/ai-manus
VERCEL_TOKEN=$(cat /home/sync/vercel.token)
bunx vercel --prod --yes --token "$VERCEL_TOKEN"
```
  - Repo root is linked to `dzeck-ai` (`.vercel/project.json`); project has
    `rootDirectory: frontend`, framework vite, `VITE_API_URL` env set
    (all targets). Vercel builds `frontend/` remotely.
  - Root `.vercelignore` excludes `backend/.venv`, node_modules, logs, dist.
  - `frontend/.vercel/project.json` still points at phantom project
    `frontend` — do NOT run `vercel` from `frontend/`.
- Deployment Protection (SSO) is ON: direct `*.vercel.app` deployment URLs
  redirect to vercel.com SSO. The production domains (dzeck-ai.vercel.app,
  dzeck.vercel.app) are public. Verify prod content via the domain, not the
  deployment URL.
- GitHub auto-deploy on push STALLED after commit 0d0608b (04:55) — pushes
  after that did not trigger `dzeck-ai` builds. Until the integration is
  re-checked in the Vercel dashboard, deploy manually via the CLI command
  above after every push.
- Verify the live bundle actually changed (cache-bust + hash compare):
```bash
curl -s "https://dzeck-ai.vercel.app/?cb=$(date +%s)" | grep -oE 'index-[a-f0-9]+\.js'
ls frontend/dist/assets | grep -E "^index-"   # hashes must match
```
- SPA fallback via `frontend/vercel.json` rewrite; WS auth via `?token=` in
  `buildWsUrl`, `src/api/client.ts`. Verified working: login, session list,
  chat history, live WS chat, mobile layout (fixed header/input).

## 8. CODE MAP (where things live)
- `backend/app/main.py` — FastAPI lifespan (Mongo → Beanie → Redis)
- `backend/app/domain/services/agent_domain_service.py` — CHAT vs AGENT mode, sandbox bootstrap
- `backend/app/domain/services/agent_task_runner.py` — task execution (`_run_chat` for Lite mode;
  contains the **agent-mode gate**: chat-mode replies that look like tool work
  return `{"action":"request_agent_mode",...}` JSON which the runner converts
  into a MessageEvent with `metadata.agent_mode_request` → frontend renders
  "Continue in Agent mode / Cancel" buttons)
- `backend/app/infrastructure/external/llm/langchain_llm.py` — `strip_reasoning()`
- `backend/app/infrastructure/storage/{mongodb,redis}.py` — DB/redis clients
- `backend/app/infrastructure/external/sandbox/` — InstaBox provider (browser/shell tools)
- `frontend/src/pages/LandingPage.vue` — public marketing page at `/` (Dzeck brand;
  prompt typed there is stored via `setPendingHomeMessage` + localStorage
  `dzeck_pending_prompt` and pre-fills the home ChatBox after login)
- `frontend/src/pages/ChatPage.vue` — main chat UI (mobile hamburger, message column;
  `agentModeRequestAt()` gates the confirmation buttons to the last assistant
  message in chat mode while idle; accept = PATCH `/sessions/{id}/mode` → agent
  then re-send task)
- `frontend/src/components/ChatBox.vue` — TipTap composer; Enter behavior:
  desktop = send / Shift+Enter = newline; touch devices (`pointer: coarse`)
  = Enter newline, send via button
- `frontend/src/components/icons/DzeckLogoMark.vue` — official brand mark (logo.svg);
  `ManusLogoMark.vue` and `ManusLogoTextIcon.vue` are kept-name wrappers around it
- `frontend/src/components/SessionSidebar.vue` — sidebar + mobile drawer
- `frontend/src/components/toolViews/` — tool renderers (browser screenshot, shell terminal)
- `frontend/vite.config.ts` — proxy + allowedHosts
- `mini-services/cdp-proxy/` — CDP relay :3010 (local-backend mode only; upstream → InstaBox :9222)

## 9. DEFINITION OF DONE (checklist before telling the user "selesai")
1. Lint clean if code changed.
2. Services up and verified through the PUBLIC URL with agent-browser (login + chat visible).
3. Screenshot read with your own eyes (not assumed).
4. Changes committed & pushed to `origin/zai-deploy`.
5. `bash backup.sh` executed.
6. Report to user in plain language: what broke, what you fixed, proof (describe what's on screen).

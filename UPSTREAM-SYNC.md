# Strategi Sinkronisasi dengan Upstream (Simpleyyt/ai-manus)

Repo ini adalah **fork** dari [Simpleyyt/ai-manus](https://github.com/Simpleyyt/ai-manus)
dengan kustomisasi InstaBox + perbaikan UI/kualitas respon.

## Struktur Branch

| Branch | Isi | Cara update |
|---|---|---|
| `main` | Mirror bersih dari upstream (tanpa modifikasi) | Tombol **Sync fork** di GitHub, atau `git pull upstream main` |
| `custom/instabox` | **Semua kustomisasi kita** di atas `main` | Merge dari upstream secara manual (lihat bawah) |

## Cara Update Ketika Upstream Ada Commit Baru

```bash
# 1. Ambil commit terbaru dari upstream
git fetch upstream

# 2. Update main (mirror bersih)
git checkout main
git merge --ff-only upstream/main
git push origin main

# 3. Terapkan update ke branch kustom
git checkout custom/instabox
git merge upstream/main
# selesaikan konflik bila ada, lalu:
git push origin custom/instabox
```

Alternatif tanpa terminal: gunakan tombol **Sync fork** pada halaman GitHub
fork, lalu di lokal `git pull origin main` dan merge ke `custom/instabox`.

## Apakah Aman?

**Ya, umumnya aman.** Kustomisasi kita terkonsentrasi di file tertentu.
Konflik hanya mungkin terjadi **jika upstream mengedit baris yang sama**
pada file-file ini:

### Backend (risiko konflik rendah–sedang)
- `backend/app/domain/models/agent_output.py` — skema structured output
- `backend/app/domain/services/prompts/{system,planner,execution,manus}.py`
- `backend/app/domain/services/agent_task_runner.py` — routing chat/task
- `backend/app/domain/services/agent_domain_service.py` — ErrorEvent streaming
- `backend/app/domain/services/agents/planner.py`
- `backend/app/infrastructure/storage/redis.py` — fallback fakeredis
- `backend/app/infrastructure/external/sandbox/docker_sandbox.py`
- `backend/app/interfaces/api/ws_routes.py`, `backend/app/interfaces/dependencies.py`
- `backend/app/core/config.py`
- `backend/app/application/services/{auth_service,skill_runtime_service}.py`
- `backend/app/domain/services/tools/{file,shell,plan}.py`
- `backend/app/domain/skills/package.py`
- `backend/sitecustomize.py` (baru — tak akan konflik)

### Frontend (risiko konflik sedang — upstream sering menyentuh UI)
- `frontend/src/components/ChatMessage.vue` — render markdown step log
- `frontend/src/pages/{ChatPage,SharePage,HomePage}.vue` — lebar kolom 900px
- `frontend/src/composables/{useAgentEvents,useSessionPhase}.ts`
- `frontend/src/api/chatWs.ts`, `frontend/src/api/client.ts`, `frontend/src/api/agent.ts`
- `frontend/src/components/chatbox/skillChipHtml.ts`
- `frontend/src/locales/{en,zh}.ts`
- `frontend/vite.config.ts` — `allowedHosts: true`

### Infra (baru, tak akan konflik)
- `start.sh`, `sandbox/instabox-supervisord.conf`, `mini-services/cdp-proxy/`

## Konvensi yang Menjaga Merge Tetap Mudah

1. **Jangan edit file yang tidak perlu** — makin sedikit file yang disentuh,
   makin kecil peluang konflik.
2. **Beri komentar penanda** `// CUSTOM:` atau `# CUSTOM:` pada blok yang
   dimodifikasi agar mudah dikenali saat resolve konflik.
3. **Commit kecil dan tematik** — satu commit satu intent.
4. `backend/.env` **tidak pernah di-commit** (gitignore) — semua kredensial
   (NVIDIA NIM, MongoDB, Redis Cloud, Tavily) tinggal di `.env` lokal/sandbox,
   jadi update upstream tidak akan pernah menyentuh secret.

## Runtime yang Tidak Masuk Git

- `backend/.env` — kredensial (NVIDIA NIM, MongoDB Atlas, Redis Cloud, Tavily,
  JWT, `SANDBOX_API_URL` InstaBox)
- `backend.log`, `frontend.log`, log mini-services
- Database SQLite / file sandbox

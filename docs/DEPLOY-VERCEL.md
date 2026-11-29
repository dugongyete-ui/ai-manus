# Deploy Frontend ke Vercel (backend tetap di InstaBox)

## Arsitektur

```
Browser user
   │  https://<app>.vercel.app            (frontend statis, Vue SPA)
   │
   ├── REST  ──────────┐
   └── WebSocket ──────┤ (langsung, cross-origin, CORS backend terbuka)
                       ▼
   https://9222-agrce4iuwsiqzatqqkfnsz7era.instabox.tech
   (FastAPI backend di mesin InstaBox, di-manage supervisor,
    sandbox tool API 8080 internal, CDP 8222 internal, VNC 6901,
    Redis lokal 127.0.0.1:6379 untuk session, MongoDB Atlas cloud)
```

Tidak butuh Redis Cloud (free plan sudah tiada): Redis berjalan di mesin
InstaBox sendiri (`manus-redis`, data di `/data/redis`, persistent).

## Langkah deploy (sekali, ~5 menit)

1. Pastikan kode terbaru sudah di GitHub fork
   (`dugongyete-ui/ai-manus`, branch `zai-deploy`).

2. Buka https://vercel.com → **Add New Project** → **Import Git Repository**
   → pilih `dugongyete-ui/ai-manus`.

3. Pada konfigurasi build:
   - **Root Directory**: `frontend`
   - **Framework Preset**: Vite (terdeteksi otomatis dari `frontend/vercel.json`)
   - **Build Command**: `npm run build`
   - **Output Directory**: `dist`

4. **Environment Variables** (Production + Preview):
   - `VITE_API_URL` = `https://9222-agrce4iuwsiqzatqqkfnsz7era.instabox.tech`

   (nilai ini juga ada di `frontend/.env.production.example`)

5. **Deploy**. Selesai — setiap push ke GitHub otomatis redeploy.

## Alternatif via CLI

```bash
cd frontend
npm i -g vercel
cp .env.production.example .env.production
vercel --prod          # login via browser saat pertama kali
```

## Catatan penting

- **WebSocket**: frontend memanggil `wss://9222-…instabox.tech/api/v1/ws/*`
  langsung (bukan lewat Vercel) — Vercel rewrites tidak mendukung WS. Sudah
  ditangani `buildWsUrl()` di `src/api/client.ts`.
- **Login**: user login memakai backend InstaBox; session token tersimpan di
  Redis lokal mesin (persistent selama mesin hidup).
- **Backend hilang/restart?** Backend auto-start oleh supervisor di mesin
  InstaBox (`manus-backend`, `manus-redis`). Cek:
  `supervisorctl -c /data/manus-sandbox/supervisord.conf status`
- **Kalau InstaBox machine di-pause**: mode Chat (Lite) tidak butuh sandbox
  dan tetap jalan; mode Agent baru butuh mesin aktif.
- **Rotasi token GitHub**: token `ghp_…` pernah melewati chat — disarankan
  di-rotate di github.com/settings/tokens setelah deployment stabil.

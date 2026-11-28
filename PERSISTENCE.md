# Persistensi Project — AI Manus di Sandbox z.ai

## Pertanyaan kunci

> "Gimana supaya project ini tidak hilang kalau sandbox z.ai ter-reset?"

## Jawaban singkat

Project ini **memang bisa hilang** jika sandbox z.ai di-reset, karena semua
file lokal (`/home/z/ai-manus`) hidup di disk sandbox yang tidak dijamin
permanen. Karena itu seluruh bagian penting disimpan di luar sandbox:

| Komponen | Lokasi | Hilang saat sandbox reset? |
|---|---|---|
| **Kode** (backend + frontend + scripts) | GitHub fork: `dugongyete-ui/ai-manus` branch `custom/instabox` | Tidak |
| **Secret/config** (`backend/.env`: NVIDIA, MongoDB, Redis, Tavily, JWT) | Secret gist `ai-manus-env-backup` (akses butuh token GitHub) | Tidak |
| **Data chat, user, sesi** | MongoDB Atlas (`cluster0.vmiek8b.mongodb.net`) | Tidak |
| **Cache/queue** | Redis Cloud (`redis-14320...redislabs.com`) | Tidak |
| **Sandbox tools (shell/browser komputer)** | InstaBox microVM (layanan eksternal, disk `/data` persistent) | Tidak |
| `node_modules`, `.venv`, logs | Lokal sandbox | Ya — tapi **re-instal otomatis** oleh restore script |

Artinya: satu-satunya yang benar-benar hilang adalah dependensi yang bisa
di-install ulang. **Semua yang tidak bisa di-install ulang ada di cloud/GitHub.**

## Cara restore setelah sandbox ter-reset

Di sandbox baru, jalankan:

```bash
bash scripts/restore.sh
```

Script ini otomatis:
1. Clone repo dari GitHub (branch `custom/instabox`) — atau `git pull` jika sudah ada.
2. Ambil `backend/.env` dari secret gist (dicari via API berdasarkan deskripsi
   `ai-manus-env-backup`, jadi id gist tidak perlu disimpan).
3. Buat venv Python + `pip install -e .`
4. `bun install` / `npm install` frontend.
5. Jalankan `start.sh` (backend :8000, frontend :3000, cdp-proxy :3010).

Login tetap memakai akun yang sudah ada (password tersimpan di MongoDB Atlas,
tidak ikut hilang).

## Cara backup perubahan terbaru

Setiap kali ada perubahan penting, lakukan dua hal:

```bash
# 1. Commit & push kode
git add -A && git commit -m "..." && git push origin custom/instabox

# 2. Backup .env kalau isinya berubah (diagram kredensial baru, dsb.)
bash scripts/backup-env.sh
```

`backup-env.sh` membuat/meng-update **satu** secret gist yang sama (id di-cache
di `.gist-id`). Secret gist = tidak muncul di profil/pencarian, hanya bisa
dibuka yang punya URL + token.

## Keamanan

- Repo fork bersifat **public** (turunan fork) → `.env` TIDAK PERNAH di-commit.
- Token GitHub hanya hidup di URL remote git lokal (`origin`) dan file lokal.
- Secret gist URL tidak dicatat di repo; dicari via API dengan token.

## Sinkronisasi upstream (Simpleyyt/ai-manus)

Lihat `UPSTREAM-SYNC.md` untuk strategi lengkap: semua modifikasi kita
terkonsentrasi di branch `custom/instabox`; upstream di-fetch dan di-merge
periodically, konflik hanya mungkin muncul di file yang kita ubah (daftar
file tersebut ada di dokumen itu).

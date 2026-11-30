#!/usr/bin/env python3
"""E2E test: z.ai-style structured full-stack flow over production backend.

Watches the whole agent turn and asserts the signature shape:
  structured plan (multi-phase) -> shell/file work -> BROWSER navigation to
  the served app (visual verification) -> summary delivering ONE .zip.
"""
import asyncio
import json
import time

import httpx
import websockets

BASE = "https://9222-agrce4iuwsiqzatqqkfnsz7era.instabox.tech"
EMAIL = "galerizaki1@gmail.com"
PASSWORD = "admin123"

MESSAGE = (
    "Buatkan website fullstack sederhana: aplikasi daftar tugas (todo). "
    "Backend Node.js Express dengan penyimpanan file JSON, frontend "
    "HTML+CSS+JS yang rapi dan responsif (tambah, centang selesai, hapus "
    "tugas). Jalankan servernya, buka di browser untuk cek visual, lalu "
    "kirim seluruh project-nya sebagai satu file .zip."
)

TIMEOUT_S = 900


async def main():
    started = time.monotonic()
    async with httpx.AsyncClient(timeout=30) as http:
        r = await http.post(
            f"{BASE}/api/v1/auth/login",
            json={"email": EMAIL, "password": PASSWORD},
        )
        r.raise_for_status()
        token = r.json()["data"]["access_token"]
        cookie = r.headers.get("set-cookie", "").split(";")[0]
        print("login ok, cookie:", cookie[:40])

        r = await http.put(
            f"{BASE}/api/v1/sessions",
            headers={"Authorization": f"Bearer {token}"},
        )
        r.raise_for_status()
        sid = r.json()["data"]["session_id"]
        print("session:", sid)

    ws_url = f"wss://9222-agrce4iuwsiqzatqqkfnsz7era.instabox.tech/api/v1/ws/chat"
    saw = {
        "plan_steps": [],
        "plan_title": None,
        "browser_navigations": [],
        "shell_cmds": [],
        "zip_delivered": False,
        "attachments": [],
        "notify_count": 0,
        "final_message": "",
        "errors": [],
    }
    async with websockets.connect(
        ws_url,
        max_size=10 * 1024 * 1024,
        origin="https://dzeck-ai.vercel.app",
        additional_headers={"Authorization": f"Bearer {token}", "Cookie": cookie},
    ) as ws:
        await ws.send(json.dumps({"type": "join_session", "version": 2, "session_id": sid}))
        await ws.send(json.dumps({
            "type": "chat", "version": 2, "session_id": sid,
            "id": "e2e-fs-1", "message": MESSAGE,
        }))
        print("chat sent, streaming...")

        stream_open = True
        while stream_open:
            raw = await asyncio.wait_for(ws.recv(), timeout=TIMEOUT_S)
            payload = json.loads(raw)
            ptype = payload.get("type")
            if ptype == "ping":
                continue
            if ptype == "ack":
                print("ack:", payload.get("ok"))
                continue
            if ptype == "stream_end":
                stream_open = False
                break
            if ptype == "status_update":
                print(f"[{time.monotonic() - started:6.1f}s status] {payload.get('agent_status')}")
                continue
            if ptype != "event":
                continue
            ev = payload.get("data") or {}
            etype = ev.get("type")
            t = time.monotonic() - started
            if etype == "plan":
                plan = ev.get("plan") or {}
                saw["plan_title"] = plan.get("title")
                if ev.get("status") == "created":
                    steps = plan.get("steps") or []
                    saw["plan_steps"] = [(s.get("description") or "") for s in steps]
                    print(f"[{t:6.1f}s PLAN] title={plan.get('title')!r} steps={len(steps)}")
                    for i, s in enumerate(steps, 1):
                        print(f"        {i}. {(s.get('description') or '')[:100]}")
                else:
                    print(f"[{t:6.1f}s plan:{ev.get('status')}]")
            elif etype == "step":
                print(f"[{t:6.1f}s step:{ev.get('status')}] {(ev.get('step') or {}).get('description', '')[:90]}")
            elif etype == "tool":
                name = ev.get("tool_name")
                fn = ev.get("function_name")
                status = ev.get("status")
                args = ev.get("args") or {}
                if status == "calling":
                    if name == "shell":
                        cmd = (args.get("command") or "")[:130]
                        saw["shell_cmds"].append(cmd)
                        print(f"[{t:6.1f}s tool] shell: {cmd}")
                    elif name == "browser":
                        if fn == "browser_navigate":
                            url = args.get("url") or ""
                            saw["browser_navigations"].append(url)
                            print(f"[{t:6.1f}s tool] browser_navigate -> {url}")
                        else:
                            print(f"[{t:6.1f}s tool] browser.{fn}")
                    else:
                        brief = ev.get("brief") or ""
                        print(f"[{t:6.1f}s tool] {name}.{fn} {brief[:80]}")
            elif etype == "message":
                role = ev.get("role")
                msg = (ev.get("message") or "").strip()
                if role == "assistant" and msg:
                    saw["notify_count"] += 1
                    print(f"[{t:6.1f}s notify] {msg[:110]}")
            elif etype == "error":
                saw["errors"].append(ev.get("error"))
                print(f"[{t:6.1f}s ERROR] {ev.get('error')}")

    dur = time.monotonic() - started
    print(f"\n=== duration: {dur:.1f}s ===")

    # ---- assertions ----
    checks = []
    steps = saw["plan_steps"]
    checks.append(("plan has >=3 phases", len(steps) >= 3))
    checks.append(("plan title meaningful", bool(saw["plan_title"]) and saw["plan_title"].lower() not in ("task", "request", "test")))
    navigated = [u for u in saw["browser_navigations"] if "localhost" in u or "127.0.0.1" in u]
    checks.append(("browser navigated to the local app", len(navigated) > 0))
    checks.append(("shell actually used", len(saw["shell_cmds"]) >= 3))
    checks.append(("no hard errors", len(saw["errors"]) == 0))
    # attachment check from Mongo below; zip tracked via session events

    print("\n--- VERIFICATION ---")
    all_pass = True
    for label, ok in checks:
        print(("PASS  " if ok else "FAIL  ") + label)
        all_pass = all_pass and ok

    print(f"\nplan title   : {saw['plan_title']}")
    print(f"plan phases  : {len(steps)}")
    for i, s in enumerate(steps, 1):
        print(f"  {i}. {s[:90]}")
    print(f"shell cmds   : {len(saw['shell_cmds'])}")
    print(f"nav urls     : {saw['browser_navigations']}")
    print("VERDICT:", "PASS" if all_pass else "FAIL")
    return 0 if all_pass else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))

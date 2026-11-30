#!/usr/bin/env python3
"""E2E test: real agent task over production backend WS — verifies shell
output visibility fix end-to-end (no more blind re-runs)."""
import asyncio
import json
import sys
import time
from collections import Counter

import httpx
import websockets

BASE = "https://9222-agrce4iuwsiqzatqqkfnsz7era.instabox.tech"
EMAIL = "galerizaki1@gmail.com"
PASSWORD = "admin123"

MESSAGE = (
    "Buat file /home/ubuntu/profil_dzeck.txt berisi tepat 3 baris tentang Dzeck, "
    "lalu jalankan 'wc -l' dan 'cat' pada file itu lewat shell dan sebutkan hasilnya."
)


async def main():
    started = time.monotonic()
    async with httpx.AsyncClient(timeout=30) as http:
        r = await http.post(
            f"{BASE}/api/v1/auth/login",
            json={"email": EMAIL, "password": PASSWORD},
        )
        r.raise_for_status()
        token = r.json()["data"]["access_token"]
        print("login ok")

        r = await http.put(
            f"{BASE}/api/v1/sessions",
            headers={"Authorization": f"Bearer {token}"},
        )
        r.raise_for_status()
        sid = r.json()["data"]["session_id"]
        print("session:", sid)

    ws_url = f"wss://9222-agrce4iuwsiqzatqqkfnsz7era.instabox.tech/api/v1/ws/chat?token={token}"
    events = []
    async with websockets.connect(
        ws_url,
        max_size=10 * 1024 * 1024,
        origin="https://dzeck-ai.vercel.app",
    ) as ws:
        await ws.send(json.dumps({"type": "join_session", "version": 2, "session_id": sid}))
        await ws.send(json.dumps({
            "type": "chat", "version": 2, "session_id": sid,
            "id": "e2e-1", "message": MESSAGE,
        }))
        print("chat sent, streaming events...")

        stream_open = True
        while stream_open:
            raw = await asyncio.wait_for(ws.recv(), timeout=420)
            payload = json.loads(raw)
            ptype = payload.get("type")
            if ptype == "ping":
                continue
            if ptype == "ack":
                print("ack:", payload.get("ok"))
                continue
            if ptype == "stream_end":
                stream_open = False
                print("stream_end")
                break
            if ptype == "status_update":
                print("status:", payload.get("agent_status"), f"t={time.monotonic() - started:.1f}s")
                continue
            if ptype == "event":
                ev = payload.get("data") or {}
                etype = ev.get("type")
                t = time.monotonic() - started
                if etype == "plan":
                    plan = ev.get("plan") or {}
                    steps = plan.get("steps") or []
                    print(f"[{t:6.1f}s plan:{ev.get('status')}] steps={len(steps)}: "
                          + " | ".join((s.get("description") or "")[:60] for s in steps))
                elif etype == "tool":
                    args = ev.get("args") or ev.get("function_args") or {}
                    print(f"[{t:6.1f}s tool:{ev.get('status')}] {ev.get('tool_name')}.{ev.get('function_name')} "
                          f"{json.dumps(args, ensure_ascii=False)[:150]}")
                    events.append(ev)
                elif etype == "message":
                    print(f"[{t:6.1f}s msg:{ev.get('role')}] {(ev.get('message') or '')[:140]}")
                elif etype == "error":
                    print(f"[{t:6.1f}s ERROR] {ev.get('error')}")
                else:
                    print(f"[{t:6.1f}s {etype}]")

    dur = time.monotonic() - started
    print(f"\n=== duration: {dur:.1f}s ===")

    # Behavioral assertions on the collected tool stream.
    tool_calls = [e for e in events if e.get("status") == "calling"]
    commands = []
    for e in tool_calls:
        if e.get("tool_name") == "shell" and e.get("function_name") in ("shell_exec",):
            commands.append((e.get("function_args") or {}).get("command", ""))
    dup = [c for c, n in Counter(commands).items() if n > 1]
    print(f"shell_exec commands ({len(commands)}):")
    for c in commands:
        print("  -", c[:120])
    print("duplicated identical commands:", dup if dup else "NONE")
    print("VERDICT:", "PASS" if not dup else "FAIL (blind re-runs detected)")


if __name__ == "__main__":
    asyncio.run(main())

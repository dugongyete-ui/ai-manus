import asyncio
import json
import os
import time
import urllib.request
import urllib.error
import uuid

import websockets

BASE = os.environ.get("E2E_BASE", "http://127.0.0.1:9222")
EMAIL, PASSWORD = "galerizaki1@gmail.com", "admin123"


def http_req(method, path, body=None, token=None):
    url = f"{BASE}{path}"
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode())


async def recv_until(ws, sink, predicate, timeout):
    end = time.time() + timeout
    while time.time() < end:
        remaining = max(0.1, end - time.time())
        try:
            raw = await asyncio.wait_for(ws.recv(), timeout=remaining)
        except (asyncio.TimeoutError, websockets.exceptions.ConnectionClosed):
            return False
        try:
            frame = json.loads(raw)
        except ValueError:
            continue
        sink.append(frame)
        print("    [frame]", frame.get("type"), (frame.get("event") or ""), str(frame)[:110])
        if predicate(sink):
            return True
    return False


def event_frames(frames):
    return [f for f in frames if f.get("type") == "event"]


def find_event(frames, name):
    return [f["data"] for f in event_frames(frames) if f["data"].get("event") == name]


async def run_turn(ws, session_id, message, budget):
    t0 = time.time()
    req_id = str(uuid.uuid4())
    await ws.send(json.dumps({
        "id": req_id, "version": 2, "type": "chat",
        "session_id": session_id, "message": message,
        "timestamp": int(time.time()),
    }))
    frames = []
    ok = await recv_until(ws, frames, lambda fs: any(
        f.get("type") == "stream_end" for f in fs), budget)
    total = time.time() - t0

    deltas = find_event(frames, "message_delta")
    plans = find_event(frames, "plan")
    messages = find_event(frames, "message")

    plan_created = None
    for p in plans:
        plan = p.get("plan") or {}
        if plan.get("steps") is not None:
            plan_created = plan
    plan_msg = (plan_created or {}).get("message", "")
    final_msgs = [m.get("message", "") for m in messages if m.get("role") == "assistant"]

    return {
        "stream_end": ok,
        "total_s": round(total, 1),
        "delta_chunks": len(deltas),
        "delta_chars": sum(len(d.get("delta", "")) for d in deltas),
        "plan_title": (plan_created or {}).get("title", ""),
        "plan_steps": [s.get("description", "")[:80] for s in (plan_created or {}).get("steps", [])],
        "plan_msg": plan_msg[:160],
        "final_msg": (final_msgs[-1][:200] if final_msgs else ""),
    }


async def main():
    data = http_req("POST", "/api/v1/auth/login",
                    {"email": EMAIL, "password": PASSWORD})["data"]
    token = data["access_token"]
    sdata = http_req("PUT", "/api/v1/sessions", {"title": "e2e streaming test"},
                     token=token)["data"]
    session_id = (sdata.get("session") or {}).get("id") or sdata.get("session_id")
    mode_code = http_req("PATCH", f"/api/v1/sessions/{session_id}/mode",
                         {"task_mode": "agent"}, token=token).get("code")
    print("session:", session_id, "| agent mode code:", mode_code)

    ws_url = BASE.replace("http", "ws", 1) + "/api/v1/ws/chat?token=" + token
    async with websockets.connect(ws_url, max_size=10 * 1024 * 1024) as ws:
        await ws.send(json.dumps({"id": str(uuid.uuid4()), "version": 2,
                                  "type": "join_session", "session_id": session_id}))
        await asyncio.sleep(0.5)
        try:
            while True:
                await asyncio.wait_for(ws.recv(), timeout=1.5)
        except asyncio.TimeoutError:
            pass

        print("=" * 70)
        print("TURN 1: carikan info timnas Indonesia terbaru 2026")
        t1 = await run_turn(ws, session_id,
                            "Carikan informasi timnas sepak bola Indonesia terbaru saat ini 2026",
                            180)
        for k, v in t1.items():
            print(f"  {k}: {v}")

        print("=" * 70)
        print("TURN 2: kirim rangkuman nya jadi file .md (context check)")
        t2 = await run_turn(ws, session_id,
                            "kirim rangkuman nya jadi file .md",
                            180)
        for k, v in t2.items():
            print(f"  {k}: {v}")

    verdict_streaming = t1["delta_chunks"] >= 3
    verdict_context = (
        "mengumpulkan informasi terbaru" not in t2["plan_msg"].lower()
        and any(("md" in s.lower() or "rangkuman" in s.lower() or "susun" in s.lower())
                for s in t2["plan_steps"])
    )
    print("=" * 70)
    print("STREAMING VERDICT (>=3 delta chunks turn1):", "PASS" if verdict_streaming else "FAIL")
    print("CONTEXT VERDICT (turn2 builds on prior work):", "PASS" if verdict_context else "FAIL")
    print("session_id:", session_id)


asyncio.run(main())

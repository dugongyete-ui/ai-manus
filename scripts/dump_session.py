#!/usr/bin/env python3
"""Dump full event timeline for specific sessions."""
import sys
import json

MONGO_URI = (
    "mongodb://galerizaki_db_user:wTkfzrqewY5qCxYG@"
    "ac-sygfbaj-shard-00-00.vmiek8b.mongodb.net:27017,"
    "ac-sygfbaj-shard-00-01.vmiek8b.mongodb.net:27017,"
    "ac-sygfbaj-shard-00-02.vmiek8b.mongodb.net:27017/manus"
    "?ssl=true&replicaSet=atlas-oq6yjk-shard-0&authSource=admin"
    "&retryWrites=true&w=majority"
)

SIDS = sys.argv[1:]


def show_event(ev, indent="    "):
    t = ev.get("type")
    ts = str(ev.get("timestamp") or "")[11:19]
    if t == "message":
        role = ev.get("role")
        msg = (ev.get("message") or "")[:300].replace("\n", " | ")
        meta = ev.get("metadata")
        extra = " [agent_mode_request]" if meta and meta.get("agent_mode_request") else ""
        atts = [a.get("file_path") or a.get("filename") for a in (ev.get("attachments") or []) if isinstance(a, dict)]
        print(f"{indent}[{ts} msg:{role}]{extra} {msg}")
        if atts:
            print(f"{indent}    attachments: {atts}")
    elif t == "plan":
        plan = ev.get("plan") or {}
        steps = plan.get("steps") or []
        print(f"{indent}[{ts} plan:{ev.get('status')}] goal={(plan.get('goal') or '')[:120]!r} "
              f"lang={plan.get('language')}")
        for s in steps:
            print(f"{indent}    step[{s.get('id')}] {s.get('status')}/success={s.get('success')}: "
                  f"{(s.get('description') or '')[:110]}")
            if s.get("result"):
                print(f"{indent}       result: {(s.get('result') or '')[:250]}")
            if s.get("error"):
                print(f"{indent}       error: {(s.get('error') or '')[:250]}")
        if plan.get("message"):
            print(f"{indent}    plan.message: {(plan.get('message') or '')[:250]}")
    elif t == "tool":
        print(f"{indent}[{ts} tool:{ev.get('status')}] {ev.get('tool_name')}.{ev.get('function_name')} "
              f"args={json.dumps(ev.get('function_args') or {}, ensure_ascii=False)[:180]}")
        br = ev.get("brief")
        if br:
            print(f"{indent}    brief: {str(br)[:160]}")
    elif t == "error":
        print(f"{indent}[{ts} error] {(ev.get('error') or '')[:300]}")
    elif t == "step":
        st = ev.get("step") or {}
        print(f"{indent}[{ts} step:{ev.get('status')}] {(st.get('description') or '')[:100]}")
    elif t == "title":
        print(f"{indent}[{ts} title] {ev.get('title')}")
    else:
        print(f"{indent}[{ts} {t}] {json.dumps({k: str(v)[:80] for k, v in ev.items() if k not in ('id', 'timestamp', 'type')}, ensure_ascii=False)[:200]}")


def main():
    from pymongo import MongoClient

    client = MongoClient(MONGO_URI, serverSelectionTimeoutMS=20000)
    db = client["manus"]
    sessions = db["sessions"]

    for sid in SIDS:
        d = sessions.find_one({"session_id": sid})
        if not d:
            print(f"session {sid}: NOT FOUND")
            continue
        print(f"\n{'=' * 100}")
        print(f"SESSION {sid} | mode={d.get('task_mode')} status={d.get('status')} "
              f"title={d.get('title')!r} created={d.get('created_at')} updated={d.get('updated_at')}")
        print(f"latest_message: {(d.get('latest_message') or '')[:200]}")
        print(f"{'=' * 100}")
        events = d.get("events") or []
        print(f"total events: {len(events)}")
        for ev in events:
            show_event(ev)
    client.close()


if __name__ == "__main__":
    sys.path.insert(0, "/home/z/ai-manus/backend")
    main()

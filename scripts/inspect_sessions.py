#!/usr/bin/env python3
"""Inspect recent sessions from MongoDB Atlas to diagnose 'ngasal' agent behavior."""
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


def main():
    from pymongo import MongoClient

    client = MongoClient(MONGO_URI, serverSelectionTimeoutMS=20000)
    db = client["manus"]

    names = db.list_collection_names()
    print("collections:", sorted(names)[:40])

    users = db["users"]
    user = users.find_one({"email": "galerizaki1@gmail.com"})
    print("user:", (user.get("_id") if user else None), (user.get("email") if user else None))
    uid = str(user["_id"]) if user else None

    sessions = db["sessions"]
    q = {"user_id": uid} if uid else {}
    docs = list(sessions.find(q).sort("updated_at", -1).limit(8))
    print(f"\n=== {len(docs)} recent sessions ===")
    for d in docs:
        sid = d.get("_id") or d.get("session_id")
        print(f"\n--- session {sid} | mode={d.get('task_mode')} status={d.get('status')} "
              f"title={(d.get('title') or '')[:60]!r} updated={d.get('updated_at')}")
        events = d.get("events") or []
        print(f"    events: {len(events)}")
        for ev in events:
            t = ev.get("type")
            if t == "message":
                role = ev.get("role")
                msg = (ev.get("message") or "")[:220].replace("\n", " | ")
                meta = ev.get("metadata")
                extra = " [agent_mode_request]" if meta and meta.get("agent_mode_request") else ""
                print(f"    [msg:{role}]{extra} {msg}")
            elif t == "plan":
                plan = ev.get("plan") or {}
                steps = plan.get("steps") or []
                print(f"    [plan:{ev.get('status')}] goal={(plan.get('goal') or '')[:90]!r}")
                for s in steps:
                    print(f"        step[{s.get('id')}] {s.get('status')}/success={s.get('success')}: "
                          f"{(s.get('description') or '')[:90]}")
                    if s.get("result"):
                        print(f"           result: {(s.get('result') or '')[:160]}")
                    if s.get("error"):
                        print(f"           error: {(s.get('error') or '')[:160]}")
            elif t == "tool":
                print(f"    [tool:{ev.get('status')}] {ev.get('tool_name')}.{ev.get('function_name')} "
                      f"args={json.dumps(ev.get('function_args') or {}, ensure_ascii=False)[:140]}")
            elif t == "error":
                print(f"    [error] {(ev.get('error') or '')[:200]}")
            elif t == "step":
                st = ev.get("step") or {}
                print(f"    [step:{ev.get('status')}] {(st.get('description') or '')[:80]}")
            else:
                print(f"    [{t}] ...")

    client.close()


if __name__ == "__main__":
    sys.path.insert(0, "/home/z/ai-manus/backend")
    main()

#!/usr/bin/env python3
"""Double-fork daemonizer so services survive the shell tool session.

Usage:
  python3 daemon_start.py --name backend --cmd ./backend/.venv/bin/uvicorn \
      --cwd /home/z/ai-manus/backend --log /home/z/ai-manus/logs/backend.log \
      --env PYTHONPATH=/home/z/ai-manus/backend -- app.main:app --host 0.0.0.0 --port 8000
"""
import argparse
import os
import sys
import time


def daemonize(cmd: list, cwd: str, log_path: str, env_extra: dict):
    pid = os.fork()
    if pid > 0:
        os.waitpid(pid, 0)  # reap first child
        return
    os.setsid()
    pid2 = os.fork()
    if pid2 > 0:
        os._exit(0)
    os.chdir(cwd)
    os.umask(0o022)
    devnull = os.open(os.devnull, os.O_RDWR)
    os.dup2(devnull, 0)
    logfd = os.open(log_path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
    os.dup2(logfd, 1)
    os.dup2(logfd, 2)
    env = dict(os.environ)
    env.update(env_extra)
    env.setdefault("PYTHONUNBUFFERED", "1")
    with open(log_path, "a") as lf:
        lf.write(f"\n[{time.strftime('%F %T')}] daemon_start launching: {' '.join(cmd)}\n")
        lf.flush()
    os.execvpe(cmd[0], cmd, env)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--name", required=True)
    p.add_argument("--cmd", required=True)
    p.add_argument("--cwd", required=True)
    p.add_argument("--log", required=True)
    p.add_argument("--env", action="append", default=[])
    p.add_argument("args", nargs=argparse.REMAINDER)
    a = p.parse_args()
    args = a.args
    if args and args[0] == "--":
        args = args[1:]
    env_extra = {}
    for e in a.env:
        k, _, v = e.partition("=")
        env_extra[k] = v
    daemonize([a.cmd] + args, a.cwd, a.log, env_extra)
    print(f"daemon {a.name} launched")


if __name__ == "__main__":
    main()

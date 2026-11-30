#!/usr/bin/env python3
"""End-to-end test of the enriched ShellToolkit against the real InstaBox sandbox."""
import asyncio
import json
import sys

sys.path.insert(0, "/home/z/ai-manus/backend")

from app.infrastructure.external.sandbox.docker_sandbox import DockerSandbox
from app.domain.services.tools.shell import ShellToolkit
from app.domain.services.tools.base import Tool


async def main():
    sandbox = DockerSandbox(ip="https://8080-agrce4iuwsiqzatqqkfnsz7era.instabox.tech")
    await sandbox.ensure_sandbox()
    tk = ShellToolkit(sandbox)

    def show(label, r):
        print(f"\n--- {label} ---")
        print(f"success={r.success}")
        print(f"message={r.message}")
        data_str = json.dumps(r.data, ensure_ascii=False)[:600] if r.data else None
        print(f"data={data_str}")

    # 1. Fast command — output should be attached directly by the sandbox.
    t = tk.get_tool("shell_exec")
    r = await t.invoke({"id": "ztest-a", "exec_dir": "/home/ubuntu", "command": "echo hello-dzeck && pwd"})
    show("shell_exec fast", r)
    assert r.data.get("output") == "hello-dzeck\n/home/ubuntu", "fast output missing!"
    assert r.data.get("status") == "completed"

    # 2. Long command — running annotation + wait carries output.
    r = await t.invoke({"id": "ztest-b", "exec_dir": "/home/ubuntu", "command": "sleep 15 && echo long-job-done && echo ERR-SIMULATED >&2"})
    show("shell_exec long (running)", r)
    assert r.data.get("status") == "running"
    assert "shell_wait" in (r.message or ""), "running hint missing!"
    assert "ztest-b" in (r.message or "")

    # 3. Wait with short timeout — success=false but output attached.
    w = tk.get_tool("shell_wait")
    r = await w.invoke({"id": "ztest-b", "seconds": 2})
    show("shell_wait timeout (2s)", r)
    assert r.success is False
    assert isinstance(r.data, dict) and r.data.get("output") is not None, "timeout wait lacks output!"

    # 4. Wait until completion — rc + full output in ONE result.
    r = await w.invoke({"id": "ztest-b", "seconds": 20})
    show("shell_wait completed", r)
    assert r.success is True
    assert r.data.get("returncode") == 0
    assert "long-job-done" in (r.data.get("output") or ""), "completed wait lacks output!"

    # 5. shell_view still works for re-reading.
    v = tk.get_tool("shell_view")
    r = await v.invoke({"id": "ztest-b"})
    show("shell_view", r)
    assert "long-job-done" in (r.data.get("output") or "")

    # 6. Failing command — the model must SEE the error text.
    r = await t.invoke({"id": "ztest-c", "exec_dir": "/home/ubuntu", "command": "ls /home/ubuntu/does-not-exist-xyz"})
    show("shell_exec failing command", r)
    output = (r.data or {}).get("output") or ""
    assert "No such file" in output or "cannot access" in output, f"error text not visible: {output!r}"

    # 7. write_to_process misuse guard is prompt-level; verify exec of interactive-free command chain works.
    r = await t.invoke({"id": "ztest-d", "exec_dir": "/home/ubuntu", "command": "python3 -c 'print(2+2)'"})
    show("shell_exec python", r)
    assert "4" in (r.data.get("output") or "")

    print("\nALL SHELL TOOLKIT TESTS PASSED")


if __name__ == "__main__":
    asyncio.run(main())

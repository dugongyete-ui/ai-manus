from typing import Optional
from app.domain.external.sandbox import Sandbox
from app.domain.services.tools.base import BaseToolkit, tool
from app.domain.models.tool_result import ToolResult

class ShellToolkit(BaseToolkit):
    """Shell tool class, providing Shell interaction related functions"""

    name: str = "shell"
    instructions: str = """
- shell_exec starts a command in a named session and returns its result:
  fast commands come back with status "completed" and the full `output`
  already attached; long-running ones return status "running" with no
  output yet — then call shell_wait, whose result ALWAYS includes the
  latest console output.
- Read the actual `output` field after every command before acting.
  Never re-run or "check" a command to see whether it worked — the
  result you already hold is the ground truth.
- shell_view is for re-reading a session (e.g. monitoring a server) or
  catching up when you were interrupted; it is NOT a required step after
  every wait.
- shell_write_to_process answers INTERACTIVE prompts of a running
  process (installers, REPLs, confirmations). To run a normal command,
  always use shell_exec — never write plain commands into a process.
- Avoid commands requiring interactive confirmation; use -y or -f flags
- Avoid commands with excessive output; redirect to files when necessary
- Chain related commands with && to minimize round-trips
- Use non-interactive `bc` for simple math, Python for anything complex; never compute mentally
- Save code to files before execution; never pipe code inline into interpreters
"""

    def __init__(self, sandbox: Sandbox):
        """Initialize Shell tool class

        Args:
            sandbox: Sandbox service
        """
        super().__init__()
        self.sandbox = sandbox

    @tool(
        description="Execute commands in a specified shell session. Use for running code, installing packages, or managing files.",
        args={
            "id": "Unique identifier of the target shell session",
            "exec_dir": "Working directory for command execution (must use absolute path)",
            "command": "Shell command to execute",
        },
    )
    async def shell_exec(
        self,
        id: str,
        exec_dir: str,
        command: str
    ) -> ToolResult:
        result = await self.sandbox.exec_command(id, exec_dir, command)
        # Long-running commands return status="running" with no output.
        # Tell the model exactly how to collect the result so it never
        # guesses or blind-retries: one shell_wait returns code + output.
        if (
            result.success
            and isinstance(result.data, dict)
            and result.data.get("status") == "running"
        ):
            result.message = (
                f"Command started in session '{id}' and is still running. "
                f"Call shell_wait(id='{id}') to block until it finishes — "
                "its result includes the full console output."
            )
        return result

    @tool(
        description="View the content of a specified shell session. Use for checking command execution results or monitoring output.",
        args={
            "id": "Unique identifier of the target shell session",
        },
    )
    async def shell_view(self, id: str) -> ToolResult:
        return await self.sandbox.view_shell(id)

    @tool(
        description="Wait for the running process in a specified shell session to return. Use after running commands that require longer runtime.",
        args={
            "id": "Unique identifier of the target shell session",
            "seconds": "Wait duration in seconds",
        },
    )
    async def shell_wait(
        self,
        id: str,
        seconds: Optional[int] = None
    ) -> ToolResult:
        result = await self.sandbox.wait_for_process(id, seconds)
        # The wait endpoint reports only the return code. Attach the latest
        # command's output so the model reads real results without an extra
        # shell_view round trip — blind re-runs were the top failure mode.
        # The full console history is NOT attached (UI renders it separately);
        # only the fresh output keeps the model context lean.
        try:
            view = await self.sandbox.view_shell(id, console=True)
            if view.success and isinstance(view.data, dict):
                data = dict(result.data or {})
                data["output"] = view.data.get("output") or ""
                result.data = data
                if not result.success:
                    result.message = (
                        f"{result.message or 'Wait timeout'} — latest console "
                        "output is attached; read it and decide the next step "
                        "(keep waiting, inspect, or fix) instead of re-running "
                        "the command."
                    )
        except Exception:
            # Attachment is best-effort; the bare wait result still flows.
            pass
        return result

    @tool(
        description="Write input to a running process in a specified shell session. Use for responding to interactive command prompts.",
        args={
            "id": "Unique identifier of the target shell session",
            "input": "Input content to write to the process",
            "press_enter": "Whether to press Enter key after input",
        },
    )
    async def shell_write_to_process(
        self,
        id: str,
        input: str,
        press_enter: bool
    ) -> ToolResult:
        return await self.sandbox.write_to_process(id, input, press_enter)

    @tool(
        description="Terminate a running process in a specified shell session. Use for stopping long-running processes or handling frozen commands.",
        args={
            "id": "Unique identifier of the target shell session",
        },
    )
    async def shell_kill_process(self, id: str) -> ToolResult:
        return await self.sandbox.kill_process(id)

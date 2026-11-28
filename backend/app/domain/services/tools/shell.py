from typing import Optional
from uuid import uuid4
from app.core.config import get_settings
from app.domain.external.sandbox import Sandbox
from app.domain.services.tools.base import BaseToolkit, tool
from app.domain.models.tool_result import ToolResult

class ShellToolkit(BaseToolkit):
    """Shell tool class, providing Shell interaction related functions"""

    name: str = "shell"
    instructions: str = """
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
        id: Optional[str] = None,
        exec_dir: Optional[str] = None,
        command: Optional[str] = None
    ) -> ToolResult:
        if not id:
            id = f"shell_{uuid4().hex[:6]}"
        return await self.sandbox.exec_command(
            id, exec_dir or get_settings().sandbox_home, command or ""
        )
    
    @tool(
        description="View the content of a specified shell session. Use for checking command execution results or monitoring output.",
        args={
            "id": "Unique identifier of the target shell session",
        },
    )
    async def shell_view(self, id: Optional[str] = None) -> ToolResult:
        if not id:
            id = f"shell_{uuid4().hex[:6]}"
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
        id: Optional[str] = None,
        seconds: Optional[int] = None
    ) -> ToolResult:
        if not id:
            id = f"shell_{uuid4().hex[:6]}"
        return await self.sandbox.wait_for_process(id, seconds)
    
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
        id: Optional[str] = None,
        input: Optional[str] = None,
        press_enter: bool = True
    ) -> ToolResult:
        if not id:
            id = f"shell_{uuid4().hex[:6]}"
        return await self.sandbox.write_to_process(id, input or "", press_enter)
    
    @tool(
        description="Terminate a running process in a specified shell session. Use for stopping long-running processes or handling frozen commands.",
        args={
            "id": "Unique identifier of the target shell session",
        },
    )
    async def shell_kill_process(self, id: Optional[str] = None) -> ToolResult:
        if not id:
            id = f"shell_{uuid4().hex[:6]}"
        return await self.sandbox.kill_process(id)

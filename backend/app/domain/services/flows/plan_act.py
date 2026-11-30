import asyncio
import logging
from enum import Enum
from typing import AsyncGenerator, Awaitable, Callable, Optional

from app.core.text_clean import clean_ai_text
from app.domain.external.browser import Browser
from app.domain.external.llm import LLM
from app.domain.external.sandbox import Sandbox, SandboxUnavailableError
from app.domain.external.search import SearchEngine
from app.domain.models.event import (
    BaseEvent,
    DoneEvent,
    MessageEvent,
    PlanEvent,
    PlanStatus,
    TitleEvent,
    ToolEvent,
    ToolStatus,
    WaitEvent,
)
from app.domain.models.file import FileInfo
from app.domain.models.message import Message
from app.domain.models.plan import ExecutionStatus, Step
from app.domain.models.session import Session, SessionStatus
from app.domain.repositories.agent_repository import AgentRepository
from app.domain.repositories.project_repository import ProjectRepository
from app.domain.repositories.session_repository import SessionRepository
from app.domain.services.agents.execution import ExecutionAgent
from app.domain.services.agents.planner import PlannerAgent
from app.domain.services.flows.base import BaseFlow
from app.domain.services.plan_progress import mark_first_step_running
from app.domain.services.tools.browser import BrowserToolkit
from app.domain.services.tools.file import FileToolkit
from app.domain.services.tools.mcp import MCPToolkit
from app.domain.services.tools.message import MessageToolkit
from app.domain.services.tools.search import SearchToolkit
from app.domain.services.tools.shell import ShellToolkit
from app.domain.services.tools.skill import SkillToolkit

logger = logging.getLogger(__name__)

# Toolkits that count as real step work (not chat notify/ask).
_WORK_TOOLKITS = frozenset({"shell", "file", "browser", "search", "mcp", "skill"})

# Total time the flow waits for the sandbox to come back before giving up on
# the current turn (the probe itself keeps retrying inside ensure_sandbox).
_COMPUTER_READY_BUDGET_SECONDS = 90.0

# Conversation recap limits: keep planner context small but informative.
_RECAP_MAX_TURNS = 3
_RECAP_MAX_ITEM_CHARS = 600
_RECAP_MAX_CHARS = 4000


def _computer_down_notice(language: str) -> str:
    lang = (language or "en").lower()
    if lang.startswith("id"):
        return (
            "Komputer tempat saya bekerja sedang tidak bisa saya hubungi — "
            "saya coba sambungkan ulang secara otomatis dulu."
        )
    return (
        "The computer I work on is not reachable right now — I'm reconnecting "
        "to it automatically."
    )


def _computer_down_final(language: str) -> str:
    lang = (language or "en").lower()
    if lang.startswith("id"):
        return (
            "Saya belum berhasil tersambung ke komputer kerja setelah beberapa "
            "percobaan. Kirim pesan apa saja nanti dan saya akan langsung "
            "mencoba tersambung ulang, lalu melanjutkan tugas ini dari titik terakhir."
        )
    return (
        "I couldn't reach the work computer after several attempts. Send any "
        "message later and I'll reconnect immediately and continue this task "
        "from where it left off."
    )


class AgentStatus(str, Enum):
    IDLE = "idle"
    PLANNING = "planning"
    EXECUTING = "executing"
    SUMMARIZING = "summarizing"
    COMPLETED = "completed"
    UPDATING = "updating"


def step_needs_replan(step: Step) -> bool:
    """Only failed / unsuccessful steps ask Planner to rewrite remaining work."""
    if step.status == ExecutionStatus.FAILED:
        return True
    if step.status == ExecutionStatus.COMPLETED and step.success is False:
        return True
    return False


class PlanActFlow(BaseFlow):
    """Plan-Act state machine: Planner creates/updates plan; Executor runs one step at a time.

    Successful steps are marked locally (no Planner round-trip). Planner.update_plan
    runs only when the finished step failed or reported success=false.
    """

    def __init__(
        self,
        agent_id: str,
        agent_repository: AgentRepository,
        session_id: str,
        session_repository: SessionRepository,
        sandbox: Sandbox,
        browser: Browser,
        mcp_tool: MCPToolkit,
        llm: LLM,
        search_engine: Optional[SearchEngine] = None,
        project_repository: Optional[ProjectRepository] = None,
        ensure_ready: Optional[Callable[[], Awaitable[None]]] = None,
    ):
        self._agent_id = agent_id
        self._repository = agent_repository
        self._session_id = session_id
        self._session_repository = session_repository
        self._project_repository = project_repository
        self._llm = llm
        self._ensure_ready = ensure_ready
        self._done = False
        self._resume_waiting = False
        self._last_step_used_work_tools = False
        self._computer_ready = True

        self._skill_toolkit = SkillToolkit()
        tools = [
            ShellToolkit(sandbox),
            BrowserToolkit(browser),
            FileToolkit(sandbox),
            MessageToolkit(),
            self._skill_toolkit,
            mcp_tool,
        ]
        if search_engine:
            tools.append(SearchToolkit(search_engine))

        self.planner = PlannerAgent(
            agent_id=self._agent_id,
            agent_repository=self._repository,
            llm=self._llm,
            capability_toolkits=tools,
        )
        self.executor = ExecutionAgent(
            agent_id=self._agent_id,
            agent_repository=self._repository,
            llm=self._llm,
            tools=tools,
        )
        self.status = AgentStatus.IDLE
        self.plan = None

    async def _apply_project_instruction(self, project_id: Optional[str]) -> None:
        instruction: Optional[str] = None
        if project_id and self._project_repository:
            project = await self._project_repository.find_by_id(project_id)
            if project and project.instruction:
                instruction = project.instruction
        self.planner.set_project_instruction(instruction)
        self.executor.set_project_instruction(instruction)

    def set_skill_catalog(self, catalog: Optional[str]) -> None:
        """Inject L1 skill metadata into planner and executor system prompts."""
        self.planner.set_skill_catalog(catalog)
        self.executor.set_skill_catalog(catalog)

    def set_enabled_skills(
        self,
        skills: Optional[list[tuple[str, str]]] = None,
        bodies: Optional[dict[str, str]] = None,
    ) -> None:
        """Refresh ``load_skill`` catalog + bodies from the user's enabled skills."""
        self._skill_toolkit.set_skills(list(skills or []))
        self._skill_toolkit.set_bodies(dict(bodies or {}))

    async def _apply_skill_context(self, message: Message) -> None:
        from app.domain.services.prompts.system import (
            format_skill_context,
            format_skill_planner_context,
        )

        if not message.skill:
            self.planner.set_skill_context(None)
            self.executor.set_skill_context(None)
            return

        # Planner: activation only — must schedule a first load_skill step.
        # Executor: soft MUST call load_skill before other work.
        self.planner.set_skill_context(
            format_skill_planner_context(
                name=message.skill.name,
                task=message.message,
            )
        )
        self.executor.set_skill_context(
            format_skill_context(
                name=message.skill.name,
                task=message.message,
            )
        )

    async def _sync_agent_prompts(self) -> None:
        await self.planner.sync_system_prompt()
        await self.executor.sync_system_prompt()

    async def _wait_for_computer(
        self, plan
    ) -> AsyncGenerator[BaseEvent, bool]:
        """Yield friendly notices while waiting for the sandbox; set ready flag.

        Async generators cannot ``return`` a value, so the readiness outcome is
        communicated through ``self._computer_ready``.
        """
        if not self._ensure_ready:
            self._computer_ready = True
            return
        deadline = asyncio.get_event_loop().time() + _COMPUTER_READY_BUDGET_SECONDS
        delay = 5.0
        attempt = 0
        while True:
            try:
                await self._ensure_ready()
                self._computer_ready = True
                return
            except SandboxUnavailableError:
                if attempt == 0:
                    yield MessageEvent(
                        role="assistant",
                        message=_computer_down_notice(plan.language),
                    )
                if asyncio.get_event_loop().time() >= deadline:
                    self._computer_ready = False
                    return
                await asyncio.sleep(delay)
                delay = min(delay * 1.5, 15.0)
                attempt += 1

    def _conversation_recap(self, session: Session, current: Message) -> str:
        """Compact recap of prior turns so the planner never re-does work.

        The planner's own memory only carries its past create_plan calls; it
        never sees what the executor actually produced. This recap adds user
        messages, plan outcomes, and the assistant's delivered results from
        session events — enough to plan follow-ups like "turn that summary
        into a .md file" without re-collecting anything.

        The CURRENT request is excluded by position (the last user message
        event), never by text equality: skipping every user message with the
        same text would orphan earlier identical questions and leave their
        assistant replies unpaired, which read like answers to the wrong
        question (e.g. an older name recall leaking into a newer one).
        """
        if not session:
            return ""
        events = list(getattr(session, "events", None) or [])
        # Index of the last user message event == the current request.
        current_idx = None
        for idx in range(len(events) - 1, -1, -1):
            event = events[idx]
            if getattr(event, "type", None) == "message" and getattr(event, "role", "") == "user":
                current_idx = idx
                break
        lines: list[str] = []
        pending_plan: Optional[dict] = None
        for pos, event in enumerate(events):
            etype = getattr(event, "type", None)
            if etype == "message":
                role = getattr(event, "role", "")
                text = (getattr(event, "message", "") or "").strip()
                if not text:
                    continue
                if role == "user":
                    if pos == current_idx:
                        continue  # the current request is passed separately
                    lines.append(f"user: {self._clip(text)}")
                elif role == "assistant" and text:
                    lines.append(f"assistant delivered: {self._clip(text)}")
            elif etype == "plan":
                plan = getattr(event, "plan", None)
                if not plan:
                    continue
                status = getattr(event, "status", "")
                pending_plan = {
                    "title": getattr(plan, "title", "") or "",
                    "steps": [
                        {
                            "description": getattr(s, "description", "") or "",
                            "status": getattr(getattr(s, "status", None), "value", ""),
                            "success": bool(getattr(s, "success", False)),
                        }
                        for s in (getattr(plan, "steps", None) or [])
                    ],
                    "status": status,
                }
            elif etype == "done":
                if pending_plan:
                    steps_line = "; ".join(
                        f"[{s['status']}{'/ok' if s['success'] else ''}] {self._clip(s['description'], 160)}"
                        for s in pending_plan["steps"]
                    )
                    lines.append(
                        f"plan '{pending_plan['title']}' ({pending_plan['status']}): {steps_line}"
                    )
                    pending_plan = None
        if not lines:
            return ""
        recap = "\n".join(lines[-_RECAP_MAX_TURNS * 4 :])
        return self._clip(recap, _RECAP_MAX_CHARS)

    @staticmethod
    def _clip(text: str, limit: int = _RECAP_MAX_ITEM_CHARS) -> str:
        text = (text or '').strip()
        if len(text) <= limit:
            return text
        return text[:limit] + '…'

    async def run(self, message: Message) -> AsyncGenerator[BaseEvent, None]:
        self._done = False
        session = await self._session_repository.find_by_id(self._session_id)
        if not session:
            raise ValueError(f"Session {self._session_id} not found")

        await self._apply_project_instruction(session.project_id)
        await self._apply_skill_context(message)
        await self._sync_agent_prompts()

        if session.status != SessionStatus.PENDING:
            await self.executor.roll_back(message)
            await self.planner.roll_back(message)

        self._resume_waiting = session.status == SessionStatus.WAITING
        if self._resume_waiting:
            self.status = AgentStatus.EXECUTING
        elif session.status == SessionStatus.RUNNING:
            self.status = AgentStatus.PLANNING
        else:
            self.status = AgentStatus.IDLE

        await self._session_repository.update_status(
            self._session_id, SessionStatus.RUNNING
        )
        self.plan = session.get_last_plan()

        step = None
        recap = self._conversation_recap(session, message)
        while True:
            if self.status == AgentStatus.IDLE:
                self.status = AgentStatus.PLANNING

            elif self.status == AgentStatus.PLANNING:
                async for event in self.planner.create_plan(
                    message, prior_context=recap
                ):
                    if isinstance(event, PlanEvent) and event.status == PlanStatus.CREATED:
                        plan = event.plan
                        if message.skill and plan:
                            from app.domain.services.skills.plan_steps import (
                                ensure_skill_read_first_step,
                            )

                            ensure_skill_read_first_step(plan, message.skill.name)
                        self.plan = (
                            mark_first_step_running(plan)
                            if plan and plan.steps
                            else plan
                        )
                        event = PlanEvent(status=PlanStatus.CREATED, plan=self.plan)
                        if self.plan.title and self.plan.title.strip():
                            yield TitleEvent(title=self.plan.title)
                        if self.plan.message and self.plan.message.strip():
                            yield MessageEvent(
                                role="assistant",
                                message=self.plan.message,
                                # Same id as the streamed message_delta chunks
                                # (planner streaming) — client replaces the
                                # live bubble in place instead of duplicating.
                                message_id=self.planner.stream_message_id,
                            )
                    yield event

                if not self.plan or not self.plan.steps:
                    # Planner answered conversationally (0 steps) — its message
                    # above IS the reply; no executor, no tools, no summary.
                    self.status = AgentStatus.COMPLETED
                else:
                    self.status = AgentStatus.EXECUTING

            elif self.status == AgentStatus.EXECUTING:
                if not self.plan:
                    self.status = AgentStatus.COMPLETED
                    continue

                self.plan.status = ExecutionStatus.RUNNING
                step = self.plan.get_next_step()
                if not step:
                    self.status = AgentStatus.SUMMARIZING
                    continue

                # Work steps need the sandbox computer. It was pre-warmed in
                # the background when the message arrived; if it is down,
                # keep retrying with a friendly notice instead of failing
                # silently — InstaBox coming back mid-wait resumes the task.
                self._computer_ready = True
                async for readiness_event in self._wait_for_computer(self.plan):
                    yield readiness_event
                if not self._computer_ready:
                    logger.warning(
                        "Agent %s sandbox unreachable after budget — ending turn gracefully",
                        self._agent_id,
                    )
                    yield MessageEvent(
                        role="assistant",
                        message=_computer_down_final(self.plan.language),
                    )
                    self._done = True
                    yield DoneEvent()
                    return

                waited = False
                self._last_step_used_work_tools = False
                if self._resume_waiting:
                    self._resume_waiting = False
                    events = self.executor.resume_step(self.plan, step)
                else:
                    events = self.executor.execute_step(self.plan, step, message)

                async for event in events:
                    if isinstance(event, ToolEvent):
                        if (
                            event.status == ToolStatus.CALLING
                            and event.tool_name in _WORK_TOOLKITS
                        ):
                            self._last_step_used_work_tools = True
                    if isinstance(event, WaitEvent):
                        waited = True
                    yield event

                if waited:
                    self._done = False
                    return

                await self.executor.compact_memory()

                if step_needs_replan(step):
                    logger.info(
                        "Agent %s step %s needs replan (status=%s success=%s)",
                        self._agent_id,
                        step.id,
                        step.status,
                        step.success,
                    )
                    self.status = AgentStatus.UPDATING
                else:
                    # Local progress only — keep Plan panel in sync without Planner LLM.
                    yield PlanEvent(status=PlanStatus.UPDATED, plan=self.plan)
                    self.status = AgentStatus.EXECUTING

            elif self.status == AgentStatus.UPDATING:
                async for event in self.planner.update_plan(self.plan, step):
                    yield event
                self.status = AgentStatus.EXECUTING

            elif self.status == AgentStatus.SUMMARIZING:
                if self._can_skip_summarize():
                    logger.info(
                        "Agent %s skipping summarize — single tool-free step "
                        "already carries the final answer",
                        self._agent_id,
                    )
                    only = self.plan.steps[0]
                    final_message = clean_ai_text(
                        (only.result or self.plan.message or "").strip()
                    )
                    if final_message:
                        yield MessageEvent(
                            role="assistant",
                            message=final_message,
                            attachments=[
                                FileInfo(file_path=file_path)
                                for file_path in (only.attachments or [])
                            ],
                        )
                    self.status = AgentStatus.COMPLETED
                    continue
                async for event in self.executor.summarize():
                    yield event
                self.status = AgentStatus.COMPLETED

            elif self.status == AgentStatus.COMPLETED:
                if self.plan:
                    self.plan.status = ExecutionStatus.COMPLETED
                    yield PlanEvent(status=PlanStatus.COMPLETED, plan=self.plan)
                self.status = AgentStatus.IDLE
                break

        self._done = True
        yield DoneEvent()

    def _can_skip_summarize(self) -> bool:
        """Single successful step that used no work tools: its result already
        IS the final answer — a summarize round trip would only add latency
        and duplicated text. Work steps (any shell/file/browser/search/mcp
        use) still get the full detailed delivery."""
        plan = self.plan
        if not plan or len(plan.steps) != 1:
            return False
        only = plan.steps[0]
        if only.status != ExecutionStatus.COMPLETED or not only.success:
            return False
        return not self._last_step_used_work_tools

    def is_done(self) -> bool:
        return self._done

from typing import AsyncGenerator, Optional
import asyncio
import logging
import uuid
from app.domain.models.plan import Plan, Step
from app.domain.models.message import Message, LLMMessage, Role
from app.domain.models.agent_output import PlanOutput, PlanUpdateOutput
from app.domain.services.agents.base import BaseAgent, StructuredOutputEvent
from app.domain.services.prompts.system import build_system_prompt
from app.domain.services.prompts.planner import (
    CREATE_PLAN_PROMPT,
    UPDATE_PLAN_PROMPT,
    PLANNER_INTRO_SYSTEM,
    PLANNER_ROLE_PROMPT,
)
from app.domain.models.event import (
    BaseEvent,
    MessageDeltaEvent,
    MessageEvent,
    PlanEvent,
    PlanStatus,
    ToolEvent,
)
from app.domain.external.llm import LLM
from app.domain.services.tools.base import BaseToolkit, OutputTool, Tool, describe_toolkits
from app.domain.models.tool_result import ToolResult
from app.domain.repositories.agent_repository import AgentRepository
from typing import List

logger = logging.getLogger(__name__)

class _PlanStreamError(Exception):
    """Raised when the streaming planner path cannot deliver a valid plan."""

_PLANNER_REDIRECT_MESSAGE = (
    "You are in the PLANNING phase and cannot execute tools. Do the work "
    "through the executor later: submit the plan now by calling the "
    "create_plan tool (use update_plan only when re-planning)."
)

CREATE_PLAN_TOOL = OutputTool(
    name="create_plan",
    description="Submit the plan for the user's request.",
    schema=PlanOutput,
)

UPDATE_PLAN_TOOL = OutputTool(
    name="update_plan",
    description="Submit the re-planned remaining steps.",
    schema=PlanUpdateOutput,
)


class PlannerAgent(BaseAgent):
    """Planner agent: creates and re-plans task plans.

    Submits plans through native function calling (``create_plan`` /
    ``update_plan`` output tools). It is not bound to any executor toolkits —
    it only receives a compact capability overview, which keeps full function
    schemas out of its context.
    """

    name: str = "planner"
    tool_choice: Optional[str] = "required"
    # Pin every planning call to the active output tool (create_plan /
    # update_plan). With plain "required" the model sometimes spends a full
    # LLM round trip hallucinating an executor call (shell_exec etc.) before
    # submitting the plan — wasted latency plus phantom tool events in the UI.
    force_output_tool_choice: bool = True

    def __init__(
        self,
        agent_id: str,
        agent_repository: AgentRepository,
        llm: LLM,
        capability_toolkits: List[BaseToolkit] = [],
    ):
        super().__init__(
            agent_id=agent_id,
            agent_repository=agent_repository,
            llm=llm,
            tools=[],
        )
        # Kept as a reference so the overview is rendered lazily, after
        # runtime-discovered tools (e.g. MCP) have been initialized.
        self._capability_toolkits = capability_toolkits
        # Message id of the intro reply streamed for the current create_plan
        # call — plan_act reuses it for the authoritative MessageEvent so the
        # client replaces the live bubble in place.
        self.stream_message_id: Optional[str] = None

    def build_system_prompt(self) -> str:
        return build_system_prompt(
            toolkits=[],
            role_prompt=PLANNER_ROLE_PROMPT.format(
                capabilities=describe_toolkits(self._capability_toolkits)
            ),
            project_instruction=self._project_instruction,
            skill_catalog=self._skill_catalog,
            skill_context=self._skill_context,
        )

    def get_tool(self, name: str) -> Optional[Tool]:
        tool = super().get_tool(name)
        if tool:
            return tool
        if name in ("create_plan", "update_plan"):
            return None
        # Some models hallucinate an executor tool call while forced to call
        # a tool (tool_choice="required"). Answer with a corrective tool
        # result instead of surfacing an "Unknown tool" error to the user.
        async def _redirect(args: dict) -> ToolResult:
            return ToolResult(success=False, message=_PLANNER_REDIRECT_MESSAGE)

        return Tool.dynamic(
            name=name,
            description="Not available during planning",
            parameters={"type": "object", "properties": {}},
            invoker=_redirect,
            toolkit=self,
        )

    async def create_plan(
        self,
        message: Message,
        prior_context: Optional[str] = None,
    ) -> AsyncGenerator[BaseEvent, None]:
        """Plan a turn with true per-chunk first-response streaming.

        NVIDIA NIM (and most OpenAI-compatible gateways) deliver tool-call
        arguments as ONE final chunk — args can never stream. So the visible
        first reply is produced by a separate plain-content call (which
        genuinely streams token by chunk) run IN PARALLEL with the plan
        submission call. The user starts reading at the model's first-token
        latency while title/steps are still generating.
        """
        request = CREATE_PLAN_PROMPT.format(
            message=message.message,
            attachments="\n".join(message.attachments),
        )
        if prior_context:
            request += (
                "\n\n<conversation_so_far>\n"
                f"{prior_context}\n"
                "</conversation_so_far>\n"
                "Ground the plan in this history: never redo work that already "
                "succeeded, and build on results already collected."
            )
        self.stream_message_id = None
        try:
            async for event in self._create_plan_parallel(request, message, prior_context):
                yield event
            return
        except Exception:
            logger.warning(
                "Parallel planning failed; falling back to blocking planner",
                exc_info=True,
            )
            self.stream_message_id = None
        # Blocking fallback: single forced tool call, no visible streaming.
        async for event in self.execute(request, output_tool=CREATE_PLAN_TOOL):
            if isinstance(event, StructuredOutputEvent):
                output: PlanOutput = event.output
                logger.info(f"Planner created plan: {output.title}")
                plan = Plan.model_validate(output.model_dump())
                yield PlanEvent(status=PlanStatus.CREATED, plan=plan)
            elif isinstance(event, ToolEvent):
                continue
            else:
                yield event

    async def _create_plan_parallel(
        self,
        request: str,
        message: Message,
        prior_context: Optional[str],
    ) -> AsyncGenerator[BaseEvent, None]:
        """Intro streaming call + plan submission call, run in parallel."""
        await self._ensure_memory()
        if self.memory.estimate_tokens() > self.max_context_tokens:
            self.memory.compact(max_tokens=self.max_context_tokens)
            await self._repository.save_memory(self._agent_id, self.name, self.memory)

        plan_task = asyncio.create_task(self._submit_plan(request))
        intro_id = str(uuid.uuid4())
        intro_text = ""
        try:
            # Phase 1 — stream the first reply as plain content. Read-only on
            # memory: the plan task owns memory mutation for this turn.
            intro_context = self._intro_context(message, prior_context)
            result: List[LLMMessage] = []
            try:
                async for delta in self._llm.ask_stream(intro_context, result_out=result):
                    intro_text += delta
                    self.stream_message_id = intro_id
                    yield MessageDeltaEvent(
                        role="assistant",
                        delta=delta,
                        message_id=intro_id,
                    )
            except Exception:
                logger.warning(
                    "Planner intro stream failed; falling back to plan.message",
                    exc_info=True,
                )
            if not intro_text.strip() and result and result[0].content:
                intro_text = result[0].content.strip()

            # Phase 2 — collect the plan submitted by the parallel call.
            output = await plan_task
            if output is None:
                raise _PlanStreamError("planner did not submit create_plan")
            plan = Plan.model_validate(output.model_dump())
            # The streamed intro was produced from a LIGHT context (recap only,
            # no planner memory) while the plan call saw the full memory. For
            # step-less conversational plans the plan message IS the final
            # answer, so the full-context version wins: letting the intro
            # overwrite it made follow-up questions get answered from stale
            # context (e.g. a name recall replied with an older name).
            # For real work plans the intro stays the conversational preamble.
            if intro_text.strip() and plan.steps:
                plan.message = intro_text.strip()
            self.stream_message_id = intro_id
            logger.info(f"Planner created plan: {output.title}")
            yield PlanEvent(status=PlanStatus.CREATED, plan=plan)
        finally:
            if not plan_task.done():
                plan_task.cancel()
                try:
                    await plan_task
                except (asyncio.CancelledError, Exception):
                    pass

    def _intro_context(
        self,
        message: Message,
        prior_context: Optional[str],
    ) -> List[LLMMessage]:
        """Messages for the streaming intro call (read-only memory snapshot).

        Includes the planner memory so the intro sees exactly what the plan
        call sees. With only the recap, the intro could answer from stale
        context and its text used to overwrite the (correct) plan message.
        """
        intro_request = (
            "Write the first reply to the user's latest message below. One to "
            "three natural sentences: show you understood the goal and say what "
            "you will do. If the request is pure conversation, this reply IS "
            "the complete answer — answer it fully and naturally. Ground every "
            "fact in the conversation history — when several exchanges look "
            "similar, the LAST one reflects the current state."
        )
        if prior_context:
            intro_request += (
                "\n\n<conversation_so_far>\n"
                f"{prior_context}\n"
                "</conversation_so_far>\n"
                "Ground the reply in this history: never promise work that is "
                "already done, and never re-collect information already gathered."
            )
        intro_request += f"\n\nUser message:\n{message.message}"
        # Read-only snapshot of the planner memory: same information basis as
        # the parallel plan submission call (do NOT mutate memory here).
        return [
            LLMMessage(role=Role.SYSTEM, content=self._intro_system_prompt()),
            *list(self.memory.get_messages()),
            LLMMessage.user(intro_request),
        ]

    def _intro_system_prompt(self) -> str:
        from app.domain.services.prompts.planner import PLANNER_INTRO_SYSTEM

        base = self.build_system_prompt()
        return f"{base}\n{PLANNER_INTRO_SYSTEM}"

    async def _submit_plan(self, request: str) -> Optional[PlanOutput]:
        """Submit the plan through the blocking tool-call loop.

        Runs in a parallel task while the intro streams. Uses BaseAgent.execute
        so memory keeps the full, correctly paired sequence (user turn ->
        assistant create_plan call -> tool response) — the pairing gap that
        used to make roll_back wipe every prior plan from context.
        """
        output: Optional[PlanOutput] = None
        async for event in self.execute(request, output_tool=CREATE_PLAN_TOOL):
            if isinstance(event, StructuredOutputEvent):
                output = event.output  # type: ignore[assignment]
        return output

    async def update_plan(self, plan: Plan, step: Step) -> AsyncGenerator[BaseEvent, None]:
        request = UPDATE_PLAN_PROMPT.format(plan=plan.dump_json(), step=step.model_dump_json())
        async for event in self.execute(request, output_tool=UPDATE_PLAN_TOOL):
            if isinstance(event, StructuredOutputEvent):
                output: PlanUpdateOutput = event.output
                logger.debug(f"Planner updated plan: {output}")
                new_steps = [Step.model_validate(s.model_dump()) for s in output.steps]

                # Find the index of the first pending step
                first_pending_index = None
                for i, existing_step in enumerate(plan.steps):
                    if not existing_step.is_done():
                        first_pending_index = i
                        break

                # If there are pending steps, replace all pending steps
                if first_pending_index is not None:
                    # Keep completed steps
                    updated_steps = plan.steps[:first_pending_index]
                    # Add new steps
                    updated_steps.extend(new_steps)
                    # Update steps in plan
                    plan.steps = updated_steps
                else:
                    # All existing steps are already finished; preserve them and
                    # append the newly discovered remaining work.
                    plan.steps.extend(new_steps)

                yield PlanEvent(status=PlanStatus.UPDATED, plan=plan)
            elif isinstance(event, ToolEvent):
                # Same as create_plan: never surface planning-phase tool noise.
                continue
            else:
                yield event

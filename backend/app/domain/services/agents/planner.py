from typing import AsyncGenerator, Optional
import logging
import uuid
from app.domain.models.plan import Plan, Step
from app.domain.models.message import Message, LLMMessage
from app.domain.models.agent_output import PlanOutput, PlanUpdateOutput
from app.domain.services.agents.base import BaseAgent, StructuredOutputEvent
from app.domain.services.agents.plan_stream import PlanArgsScanner
from app.domain.services.prompts.system import build_system_prompt
from app.domain.services.prompts.planner import (
    CREATE_PLAN_PROMPT,
    UPDATE_PLAN_PROMPT,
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
        # Streaming state for the current create_plan call (see below).
        self.stream_message_id: Optional[str] = None
        self.stream_message_delivered: bool = False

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

    async def create_plan(self, message: Message) -> AsyncGenerator[BaseEvent, None]:
        request = CREATE_PLAN_PROMPT.format(
            message=message.message,
            attachments="\n".join(message.attachments)
        )
        self.stream_message_id = None
        self.stream_message_delivered = False
        # Fast path: stream the create_plan tool-call args as they generate
        # and forward the (first-schema-field) ``message`` text to the user
        # per chunk. Falls back to the blocking path on any failure.
        try:
            async for event in self._create_plan_streaming(request):
                yield event
            return
        except Exception:
            logger.warning(
                "Streaming create_plan failed; falling back to blocking planner",
                exc_info=True,
            )
        async for event in self.execute(request, output_tool=CREATE_PLAN_TOOL):
            if isinstance(event, StructuredOutputEvent):
                output: PlanOutput = event.output
                logger.info(f"Planner created plan: {output.title}")
                plan = Plan.model_validate(output.model_dump())
                yield PlanEvent(status=PlanStatus.CREATED, plan=plan)
            elif isinstance(event, ToolEvent):
                # Planning never executes tools. Hallucinated executor calls
                # (redirected to a corrective stub) must not reach the user's
                # timeline as phantom tool runs.
                continue
            else:
                yield event

    async def _create_plan_streaming(
        self,
        request: str,
    ) -> AsyncGenerator[BaseEvent, None]:
        """Streaming variant of create_plan via native tool-call args deltas.

        Memory is only mutated after the plan validates, so a mid-stream
        failure leaves state untouched for the blocking fallback.
        """
        await self._ensure_memory()
        user_msg = LLMMessage.user(request)
        context = list(self.memory.get_messages()) + [user_msg]
        if self.memory.estimate_tokens() > self.max_context_tokens:
            self.memory.compact(max_tokens=self.max_context_tokens)
            await self._repository.save_memory(self._agent_id, self.name, self.memory)
            context = list(self.memory.get_messages()) + [user_msg]

        scanner = PlanArgsScanner()
        message_id = str(uuid.uuid4())
        result: List[LLMMessage] = []
        emitted = False
        # Mirror BaseAgent.execute(): activate the output tool so
        # get_tool_schemas() includes it and tool_choice pins to create_plan
        # (without this the request goes out with empty tools + "required"
        # and the API rejects it with 400).
        self._output_tool = CREATE_PLAN_TOOL
        try:
            async for delta in self._llm.ask_stream(
                context,
                tools=self.get_tool_schemas(),
                tool_choice=self._effective_tool_choice(),
                result_out=result,
            ):
                msg_delta, _steps = scanner.feed(delta)
                if msg_delta:
                    emitted = True
                    self.stream_message_id = message_id
                    yield MessageDeltaEvent(
                        role="assistant",
                        delta=msg_delta,
                        message_id=message_id,
                    )
            tail = scanner.finish()
            if tail:
                emitted = True
                self.stream_message_id = message_id
                yield MessageDeltaEvent(
                    role="assistant",
                    delta=tail,
                    message_id=message_id,
                )

            final = result[0] if result else None
            if final is None or not final.tool_calls:
                raise _PlanStreamError("planner streamed no tool call")
            args = next(
                (
                    tc.args
                    for tc in final.tool_calls
                    if tc.name == CREATE_PLAN_TOOL.name
                ),
                None,
            )
            if args is None:
                raise _PlanStreamError(
                    f"planner called {final.tool_calls[0].name} instead of create_plan"
                )
            output = CREATE_PLAN_TOOL.validate(args)
            plan = Plan.model_validate(output.model_dump())

            # Keep memory identical to the blocking path (user turn + assistant
            # tool call), persisted only after the plan validates.
            self.memory.add_messages([user_msg, final])
            await self._repository.save_memory(self._agent_id, self.name, self.memory)

            self.stream_message_id = message_id
            logger.info(f"Planner streamed plan: {output.title}")
            yield PlanEvent(status=PlanStatus.CREATED, plan=plan)
        except Exception:
            if emitted:
                # Close the live bubble with what streamed so far; the flow
                # still emits the authoritative plan.message afterwards with
                # the same message_id, so the client replaces it in place.
                self.stream_message_delivered = True
                self.stream_message_id = message_id
                yield MessageEvent(
                    role="assistant",
                    message=scanner.message_so_far,
                    message_id=message_id,
                )
            raise
        finally:
            self._output_tool = None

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

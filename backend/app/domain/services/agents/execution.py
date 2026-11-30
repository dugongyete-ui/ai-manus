from typing import AsyncGenerator, List
import logging

from app.domain.external.llm import LLM
from app.domain.models.agent_output import FinalResult, StepReport
from app.domain.models.event import (
    BaseEvent,
    ErrorEvent,
    MessageEvent,
    StepEvent,
    StepStatus,
    ToolEvent,
    ToolStatus,
    WaitEvent,
)
from app.domain.models.file import FileInfo
from app.domain.models.message import Message
from app.domain.models.plan import ExecutionStatus, Plan, Step
from app.domain.repositories.agent_repository import AgentRepository
from app.domain.services.agents.base import BaseAgent, StructuredOutputEvent
from app.domain.services.prompts.execution import (
    EXECUTION_ROLE_PROMPT,
    SUMMARIZE_PROMPT,
    build_execution_request,
    build_resume_request,
)
from app.domain.services.prompts.system import build_system_prompt
from app.domain.services.tools.base import BaseToolkit, OutputTool

logger = logging.getLogger(__name__)

COMPLETE_STEP_TOOL = OutputTool(
    name="complete_step",
    description=(
        "Report the outcome of the current plan step ONLY when its work is "
        "actually finished and verified. Steps that need no computer work "
        "complete directly with your answer; tool steps complete after the "
        "work was run and checked."
    ),
    schema=StepReport,
)

DELIVER_RESULT_TOOL = OutputTool(
    name="deliver_result",
    description="Deliver the final task result and its files to the user.",
    schema=FinalResult,
)


class ExecutionAgent(BaseAgent):
    """Execution agent: carries out one plan step with tools, then complete_step."""

    name: str = "execution"

    def __init__(
        self,
        agent_id: str,
        agent_repository: AgentRepository,
        llm: LLM,
        tools: List[BaseToolkit],
    ):
        super().__init__(
            agent_id=agent_id,
            agent_repository=agent_repository,
            llm=llm,
            tools=tools,
        )

    def build_system_prompt(self) -> str:
        return build_system_prompt(
            toolkits=self.toolkits,
            role_prompt=EXECUTION_ROLE_PROMPT,
            project_instruction=self._project_instruction,
            skill_catalog=self._skill_catalog,
            skill_context=self._skill_context,
        )

    async def _fan_out_step(
        self,
        plan: Plan,
        step: Step,
        events,
    ) -> AsyncGenerator[BaseEvent, None]:
        async for event in events:
            if isinstance(event, ErrorEvent):
                step.status = ExecutionStatus.FAILED
                step.error = event.error
                yield StepEvent(status=StepStatus.FAILED, step=step)
            elif isinstance(event, StructuredOutputEvent):
                report: StepReport = event.output
                step.status = ExecutionStatus.COMPLETED
                step.success = report.success
                step.result = report.result
                step.attachments = report.attachments
                # Outcome stays on the StepEvent (chat timeline under StepGroup).
                # Do not also emit MessageEvent — that would break consecutive
                # stepGroup pb-0 connection in the UI.
                yield StepEvent(status=StepStatus.COMPLETED, step=step)
                continue
            elif isinstance(event, MessageEvent):
                continue
            elif isinstance(event, ToolEvent):
                if event.function_name == "message_ask_user":
                    if event.status == ToolStatus.CALLING:
                        yield MessageEvent(
                            message=event.function_args.get("text", "")
                        )
                    elif event.status == ToolStatus.CALLED:
                        yield WaitEvent()
                        return
                    continue
            yield event

    async def execute_step(
        self, plan: Plan, step: Step, message: Message
    ) -> AsyncGenerator[BaseEvent, None]:
        request = build_execution_request(plan, step, message)
        step.status = ExecutionStatus.RUNNING
        yield StepEvent(status=StepStatus.STARTED, step=step)
        async for event in self._fan_out_step(
            plan,
            step,
            self.execute(request, output_tool=COMPLETE_STEP_TOOL),
        ):
            yield event

    async def resume_step(
        self, plan: Plan, step: Step
    ) -> AsyncGenerator[BaseEvent, None]:
        """Continue after message_ask_user with an explicit continue nudge."""
        request = build_resume_request(plan, step)
        step.status = ExecutionStatus.RUNNING
        async for event in self._fan_out_step(
            plan,
            step,
            self.execute(request, output_tool=COMPLETE_STEP_TOOL),
        ):
            yield event

    async def summarize(self) -> AsyncGenerator[BaseEvent, None]:
        async for event in self.execute(
            SUMMARIZE_PROMPT, output_tool=DELIVER_RESULT_TOOL
        ):
            if isinstance(event, StructuredOutputEvent):
                result: FinalResult = event.output
                attachments = [
                    FileInfo(file_path=file_path)
                    for file_path in result.attachments
                ]
                yield MessageEvent(message=result.message, attachments=attachments)
                continue
            if isinstance(event, MessageEvent):
                continue
            yield event

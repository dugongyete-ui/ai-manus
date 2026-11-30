from typing import Any, Dict, List, Optional, Protocol, AsyncGenerator
from app.domain.models.message import LLMMessage


class LLM(Protocol):
    """LLM gateway interface.

    Abstracts the underlying model framework (LangChain, raw SDK, …) away from
    the domain. Implementations live in ``infrastructure/external/llm`` and are
    responsible for translating :class:`LLMMessage` to/from framework types,
    tool binding, JSON repair and retries.
    """

    async def ask(
        self,
        messages: List[LLMMessage],
        tools: Optional[List[Dict[str, Any]]] = None,
        response_format: Optional[str] = None,
        tool_choice: Optional[str] = None,
    ) -> LLMMessage:
        """Send a chat request and return the assistant message.

        Args:
            messages: Full conversation context as domain messages.
            tools: Optional OpenAI-style function schemas for tool calling.
            response_format: Optional response format hint (e.g. ``json_object``).
            tool_choice: Optional tool choice directive (e.g. ``none``).

        Returns:
            The assistant :class:`LLMMessage`, with any tool calls parsed.
        """
        ...

    def ask_stream(
        self,
        messages: List[LLMMessage],
        tools: Optional[List[Dict[str, Any]]] = None,
        response_format: Optional[str] = None,
        tool_choice: Optional[str] = None,
        result_out: Optional[List[LLMMessage]] = None,
    ) -> AsyncGenerator[str, None]:
        """Stream the assistant reply as incremental text chunks.

        Yields user-visible text deltas (reasoning traces already stripped).
        When the stream completes, the fully assembled :class:`LLMMessage`
        (content + parsed tool calls) is appended to ``result_out`` so the
        caller can persist it without a second round trip. Any failure after
        deltas were yielded raises, and callers fall back to :meth:`ask`.
        """
        ...

    async def parse_json(self, text: str) -> Dict[str, Any]:
        """Extract/repair a JSON object from raw model output."""
        ...

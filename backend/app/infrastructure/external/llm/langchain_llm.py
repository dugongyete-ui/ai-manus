"""LangChain implementation of the domain :class:`LLM` gateway.

Keeps all LangChain-specific concerns — model instantiation, message
translation, tool binding, the JSON-repair chain and model-level retries —
inside the infrastructure layer, so the domain agents depend only on the
:class:`app.domain.external.llm.LLM` Protocol and domain message types.
"""
import json
import logging
import re
from functools import lru_cache
from typing import Any, AsyncGenerator, Dict, List, Optional

from langchain.chat_models import init_chat_model
from langchain.messages import (
    AIMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)
from langchain_classic.output_parsers.retry import RetryWithErrorOutputParser
from langchain_core.output_parsers import JsonOutputParser
from langchain_core.prompts import PromptTemplate

from app.core.config import Settings, get_settings
from app.domain.models.message import LLMMessage, Role, ToolCall
from app.infrastructure.external.llm.robust_json_parser import (
    RobustJsonParser,
    ToolCallParseError,
)

logger = logging.getLogger(__name__)

# Default base URL for the OrcaRouter gateway. Like OpenRouter, OrcaRouter
# exposes a provider/model namespace (e.g. ``anthropic/claude-sonnet-4.5``)
# over an OpenAI-compatible API, so it plugs into LangChain's OpenAI chat model.
ORCAROUTER_API_BASE = "https://api.orcarouter.ai/v1"

# Reasoning models (e.g. NVIDIA nemotron) emit <think>...</think> traces in
# content. Never leak them to users; strip closed blocks, truncated blocks
# (no closing tag — typically cut by max_tokens), and stray opening tags.
_THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_THINK_TRUNCATED_RE = re.compile(r"<think>.*\Z", re.DOTALL | re.IGNORECASE)
_THINK_OPEN_TAG_RE = re.compile(r"</?think>", re.IGNORECASE)


def strip_reasoning(text: str) -> str:
    """Remove reasoning traces from model output, leaving clean answer text."""
    if not text or "<think" not in text.lower():
        return text
    cleaned = _THINK_BLOCK_RE.sub("", text)
    cleaned = _THINK_TRUNCATED_RE.sub("", cleaned)
    cleaned = _THINK_OPEN_TAG_RE.sub("", cleaned)
    return cleaned.strip()


class VisibleTextStream:
    """Accumulates raw streamed output; yields reasoning-free visible deltas.

    Only emits text that is safe to show: a small tail is held back so
    partial ``<think>`` / ``</think>`` tags never leak to the user, and
    reasoning blocks are stripped before diffing. The visible text grows
    monotonically (prefix-stable), so emitted deltas always form a valid
    prefix of the final visible answer.
    """

    def __init__(self, holdback: int = 16):
        self._raw_parts: List[str] = []
        self._emitted = 0
        self._holdback = holdback

    def feed(self, chunk: str) -> str:
        if not chunk:
            return ""
        self._raw_parts.append(chunk)
        return self._diff(final=False)

    def finish(self) -> str:
        return self._diff(final=True)

    def visible_text(self) -> str:
        """Full visible (reasoning-stripped) text emitted so far."""
        return strip_reasoning("".join(self._raw_parts))

    def _diff(self, final: bool) -> str:
        visible = self.visible_text()
        safe_len = len(visible) if final else max(0, len(visible) - self._holdback)
        if safe_len <= self._emitted:
            return ""
        delta = visible[self._emitted:safe_len]
        self._emitted = safe_len
        return delta


class LangchainLLM:
    """Concrete :class:`LLM` gateway backed by LangChain chat models."""

    _JSON_PARSE_PROMPT = PromptTemplate.from_template(
        "Extract or repair the JSON from the following LLM output.\n\n{input}"
    )

    def __init__(self, settings: Optional[Settings] = None, max_retries: int = 3):
        settings = settings or get_settings()
        self._max_retries = max_retries

        kwargs: Dict[str, Any] = dict(
            model=settings.model_name,
            model_provider=settings.model_provider,
            temperature=settings.temperature,
            max_tokens=settings.max_tokens,
            base_url=settings.api_base,
        )
        if settings.extra_headers:
            kwargs["default_headers"] = settings.extra_headers
        # OrcaRouter is an OpenAI-compatible gateway. Expose it as a named
        # provider with a built-in default endpoint so users don't have to
        # point API_BASE at it manually; an explicit API_BASE still wins.
        provider = (settings.model_provider or "openai").lower()
        if provider == "orcarouter":
            kwargs["model_provider"] = "openai"
            kwargs["base_url"] = settings.api_base or ORCAROUTER_API_BASE
            provider = "openai"
        # Pass the key explicitly: relying on the OPENAI_API_KEY env bridge in
        # get_settings() breaks any Settings-injected construction (tests,
        # alternate wiring). Ollama models don't accept an api_key kwarg.
        if settings.api_key and provider != "ollama":
            kwargs["api_key"] = settings.api_key
        # Nemotron "thinking" traces burn generation tokens on every tool-loop
        # turn (measured: 1.58s -> 0.66s median per tool call with thinking
        # off, identical tool-call quality). Gate on the model family so other
        # providers never see the extra body kwarg.
        if (
            settings.llm_disable_thinking
            and "nemotron" in (settings.model_name or "").lower()
        ):
            kwargs["extra_body"] = {"chat_template_kwargs": {"thinking": False}}
        self._model = init_chat_model(**kwargs)

        self._json_output_parser = RetryWithErrorOutputParser.from_llm(
            parser=JsonOutputParser(),
            llm=self._model,
            max_retries=self._max_retries,
        )

    # ------------------------------------------------------------------
    # Message translation (domain <-> LangChain)
    # ------------------------------------------------------------------

    def _to_langchain(self, messages: List[LLMMessage]) -> List[Any]:
        lc_messages: List[Any] = []
        for m in messages:
            if m.role == Role.SYSTEM:
                lc_messages.append(SystemMessage(content=m.content))
            elif m.role == Role.USER:
                lc_messages.append(HumanMessage(content=m.content))
            elif m.role == Role.ASSISTANT:
                tool_calls = [
                    {
                        "name": tc.name,
                        "args": tc.args,
                        "id": tc.id or None,
                        "type": "tool_call",
                    }
                    for tc in m.tool_calls
                ]
                lc_messages.append(
                    AIMessage(content=m.content, tool_calls=tool_calls)
                )
            elif m.role == Role.TOOL:
                lc_messages.append(
                    ToolMessage(
                        tool_call_id=m.tool_call_id or "",
                        name=m.name,
                        content=m.content,
                    )
                )
        return lc_messages

    def _from_langchain(self, message: AIMessage) -> LLMMessage:
        tool_calls = [
            ToolCall(
                id=tc.get("id") or "",
                name=tc.get("name") or "",
                args=tc.get("args") or {},
            )
            for tc in (message.tool_calls or [])
        ]
        raw = message.content
        if isinstance(raw, str):
            content = raw
        elif raw is None:
            content = ""
        else:
            content = str(raw)
        return LLMMessage.assistant(content=strip_reasoning(content), tool_calls=tool_calls)

    # ------------------------------------------------------------------
    # LLM Protocol
    # ------------------------------------------------------------------

    async def ask(
        self,
        messages: List[LLMMessage],
        tools: Optional[List[Dict[str, Any]]] = None,
        response_format: Optional[str] = None,
        tool_choice: Optional[str] = None,
    ) -> LLMMessage:
        rf = {"type": response_format} if response_format else None

        bind_kwargs: Dict[str, Any] = {}
        if rf is not None:
            bind_kwargs["response_format"] = rf
        if tool_choice is not None:
            bind_kwargs["tool_choice"] = tool_choice
        model = self._model.bind(**bind_kwargs) if bind_kwargs else self._model
        if tools:
            model = model.bind_tools(tools)

        # Stages 1-3: RobustJsonParser repairs invalid tool call JSON locally
        # and via a cheap fixing call. Stages 4-5: this outer loop retries the
        # model, silently first then with error feedback.
        chain = model | RobustJsonParser.from_llm(self._model)

        context = self._to_langchain(messages)
        message: Optional[AIMessage] = None
        for attempt in range(self._max_retries):
            try:
                message = await chain.ainvoke(context)
                break
            except ToolCallParseError as e:
                if attempt == self._max_retries - 1:
                    raise
                logger.warning(
                    "Attempt %d/%d: tool call JSON repair failed, retrying model",
                    attempt + 1,
                    self._max_retries,
                )
                if attempt > 0:
                    # Stage 5: append the failed message and error feedback.
                    context = e.make_retry_context(context)

        logger.debug("Response from model: %s", message)
        return self._from_langchain(message)

    async def parse_json(self, text: str) -> Dict[str, Any]:
        """Extract/repair a JSON object from raw model output."""
        prompt_value = self._JSON_PARSE_PROMPT.format_prompt(input=text)
        return await self._json_output_parser.aparse_with_prompt(text, prompt_value)

    # ------------------------------------------------------------------
    # Streaming
    # ------------------------------------------------------------------

    def _stream_bind_kwargs(
        self,
        response_format: Optional[str],
        tool_choice: Optional[str],
    ) -> Dict[str, Any]:
        rf = {"type": response_format} if response_format else None
        bind_kwargs: Dict[str, Any] = {}
        if rf is not None:
            bind_kwargs["response_format"] = rf
        if tool_choice is not None:
            bind_kwargs["tool_choice"] = tool_choice
        return bind_kwargs

    async def _parse_streamed_tool_args(self, args_str: str) -> Dict[str, Any]:
        """Parse accumulated tool-call args JSON; one repair attempt, then raise."""
        try:
            parsed = json.loads(args_str or "{}")
            if isinstance(parsed, dict):
                return parsed
        except (json.JSONDecodeError, ValueError):
            pass
        try:
            repaired = await self.parse_json(args_str)
            if isinstance(repaired, dict):
                return repaired
        except Exception:
            pass
        raise ToolCallParseError(
            f"Streamed tool-call args are not valid JSON: {args_str[:200]!r}"
        )

    async def ask_stream(
        self,
        messages: List[LLMMessage],
        tools: Optional[List[Dict[str, Any]]] = None,
        response_format: Optional[str] = None,
        tool_choice: Optional[str] = None,
        result_out: Optional[List[LLMMessage]] = None,
    ) -> AsyncGenerator[str, None]:
        """Stream visible text deltas; deliver the final LLMMessage via result_out.

        Tool-call argument fragments are accumulated from ``tool_call_chunks``
        and parsed once at the end (single JSON parse per tool call — cheap
        even for multi-KB plan payloads).
        """
        bind_kwargs = self._stream_bind_kwargs(response_format, tool_choice)
        model = self._model.bind(**bind_kwargs) if bind_kwargs else self._model
        if tools:
            model = model.bind_tools(tools)

        context = self._to_langchain(messages)
        content_acc: List[str] = []
        # index -> {id, name, args_str}
        tool_acc: Dict[int, Dict[str, str]] = {}
        stream = VisibleTextStream()

        async for chunk in model.astream(context):
            content = chunk.content
            if isinstance(content, list):
                # Content blocks: keep only text parts.
                content = "".join(
                    part.get("text", "")
                    for part in content
                    if isinstance(part, dict)
                )
            if isinstance(content, str) and content:
                content_acc.append(content)
                delta = stream.feed(content)
                if delta:
                    yield delta
            for tcc in getattr(chunk, "tool_call_chunks", None) or []:
                try:
                    idx = int(tcc.get("index") or 0)
                except (TypeError, ValueError):
                    idx = 0
                entry = tool_acc.setdefault(
                    idx, {"id": "", "name": "", "args": ""}
                )
                if tcc.get("id") and not entry["id"]:
                    entry["id"] = tcc["id"]
                if tcc.get("name") and not entry["name"]:
                    entry["name"] = tcc["name"]
                frag = tcc.get("args") or ""
                if frag:
                    entry["args"] += frag

        tail = stream.finish()
        if tail:
            yield tail

        tool_calls = []
        for idx in sorted(tool_acc):
            entry = tool_acc[idx]
            if not entry["name"]:
                continue
            args = await self._parse_streamed_tool_args(entry["args"])
            tool_calls.append(
                ToolCall(
                    id=entry["id"] or f"stream_{idx}",
                    name=entry["name"],
                    args=args,
                )
            )

        final = LLMMessage.assistant(
            content=strip_reasoning("".join(content_acc)),
            tool_calls=tool_calls,
        )
        if result_out is not None:
            result_out.append(final)


@lru_cache()
def get_langchain_llm() -> LangchainLLM:
    """Return a process-wide singleton LangChain LLM gateway."""
    logger.info("Creating LangchainLLM gateway")
    return LangchainLLM()

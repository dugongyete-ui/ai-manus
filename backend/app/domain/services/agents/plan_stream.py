"""Incremental JSON scanner for streaming planner tool-call arguments.

The planner submits its plan through the ``create_plan`` output tool, whose
arguments are a flat JSON object (``message``, ``language``, ``title``,
``goal``, ``steps``). Because the ``message`` field is the FIRST field in the
schema, models emit it early — feeding the raw argument fragments through this
scanner lets the flow stream the planner's opening reply to the user while
the rest of the plan (title/goal/steps) is still generating.

The scanner is a tolerant single-pass walker: it tracks JSON structure
(strings, escapes, brace depth) and
* yields decoded ``message`` string fragments as they arrive,
* reports each ``steps`` item as soon as its object closes,
* never raises on malformed input (the planner validates the complete args
  once the stream ends).
"""
import json
from typing import Any, Dict, List, Optional, Tuple

_ESCAPES = {
    "n": "\n",
    "t": "\t",
    "r": "\r",
    "b": "\b",
    "f": "\f",
    '"': '"',
    "\\": "\\",
    "/": "/",
}


class PlanArgsScanner:
    """Streams the ``message`` field out of incremental create_plan args JSON."""

    def __init__(self) -> None:
        self.buffer = ""
        self.pos = 0
        self.depth = 0
        self.in_string = False
        self.escaped = False
        # start | key | colon | value | comma | plain | done
        self.expect = "start"
        self.key: Optional[str] = None
        self.str_kind: Optional[str] = None  # "key" | "value" | None
        self.str_open = 0
        # Live message-string decode state (None until "message" value opens).
        self._msg: Optional[Dict[str, Any]] = None
        self.message_text = ""
        self.message_closed = False
        self.completed_steps: List[dict] = []
        self._new_steps: List[dict] = []
        self._in_steps_array = False
        self._step_obj_start: Optional[int] = None
        self._step_obj_depth = 0

    # ------------------------------------------------------------------
    def feed(self, fragment: str) -> Tuple[str, List[dict]]:
        """Consume a raw args fragment; return (message_delta, new_steps)."""
        if fragment:
            self.buffer += fragment
        self._new_steps = []
        self._walk_structure()
        delta = self._decode_message_progress()
        return delta, self._new_steps

    def finish(self) -> str:
        """Flush any decodable tail (e.g. message string cut by stream end)."""
        return self._decode_message_progress(final=True)

    @property
    def message_so_far(self) -> str:
        return self.message_text

    # ------------------------------------------------------------------
    def _walk_structure(self) -> None:
        buf = self.buffer
        i = self.pos
        n = len(buf)
        while i < n:
            c = buf[i]
            if self.in_string:
                if self.escaped:
                    self.escaped = False
                    i += 1
                    continue
                if c == "\\":
                    self.escaped = True
                    i += 1
                    continue
                if c == '"':
                    self.in_string = False
                    self._on_string_close(i)
                    i += 1
                    continue
                i += 1
                continue

            if c == '"':
                self.in_string = True
                self.escaped = False
                self.str_open = i
                self.str_kind = None
                if self.depth == 1:
                    if self.expect == "key":
                        self.str_kind = "key"
                    elif self.expect == "value":
                        self.str_kind = "value"
                        if self.key == "message" and not self.message_closed:
                            self._msg = {
                                "start": i,
                                "scan": i + 1,
                                "close": None,
                            }
                i += 1
                continue

            if c in "{[":
                if self._step_obj_start is not None:
                    # Inside a steps item — track nested containers.
                    self._step_obj_depth += 1
                elif self.key == "steps" and self.depth == 1 and c == "[":
                    self._in_steps_array = True
                elif self._in_steps_array and c == "{" and self.depth == 2:
                    self._step_obj_start = i
                    self._step_obj_depth = 0
                self.depth += 1
                if self.depth == 1:
                    self.expect = "key" if c == "{" else "plain"
                i += 1
                continue

            if c in "}]":
                if (
                    c == "}"
                    and self._step_obj_start is not None
                    and self._step_obj_depth == 0
                ):
                    step = self._parse_slice(self._step_obj_start, i + 1)
                    if step is not None:
                        self._new_steps.append(step)
                    self._step_obj_start = None
                    self._step_obj_depth = 0
                elif self._step_obj_start is not None:
                    self._step_obj_depth = max(0, self._step_obj_depth - 1)
                self.depth = max(0, self.depth - 1)
                if c == "]" and self._in_steps_array and self.depth == 1:
                    self._in_steps_array = False
                if self.depth == 0:
                    self.expect = "done"
                elif self.depth == 1:
                    self.expect = "comma"
                i += 1
                continue

            if c == ":":
                if self.depth == 1 and self.expect == "colon":
                    self.expect = "value"
                i += 1
                continue

            if c == ",":
                if self.depth == 1:
                    self.expect = "key"
                i += 1
                continue

            if c.isspace():
                i += 1
                continue

            # Plain scalar (number / true / false / null)
            if self.depth == 1 and self.expect == "value":
                self.expect = "plain"
            i += 1

        self.pos = i

    def _on_string_close(self, close: int) -> None:
        kind = self.str_kind
        self.str_kind = None
        if self.depth != 1 or kind is None:
            return
        raw = self.buffer[self.str_open: close + 1]
        try:
            decoded = json.loads(raw)
        except (json.JSONDecodeError, ValueError):
            decoded = raw[1:-1]
        if kind == "key":
            self.key = decoded if isinstance(decoded, str) else None
            self.expect = "colon"
            return
        # value string closed
        if self.key == "message" and self._msg is not None:
            self._msg["close"] = close
            self.message_closed = True
        self.expect = "comma"

    def _decode_message_progress(self, final: bool = False) -> str:
        if self._msg is None:
            return ""
        buf = self.buffer
        end = self._msg["close"] if self._msg["close"] is not None else len(buf)
        i = self._msg["scan"]
        out: List[str] = []
        while i < end:
            c = buf[i]
            if c == "\\":
                if i + 1 >= end:
                    break  # partial escape — wait for the next fragment
                nxt = buf[i + 1]
                if nxt == "u":
                    if i + 6 > end:
                        break  # partial \\uXXXX — wait
                    try:
                        out.append(chr(int(buf[i + 2: i + 6], 16)))
                    except ValueError:
                        pass
                    i += 6
                    continue
                out.append(_ESCAPES.get(nxt, nxt))
                i += 2
                continue
            if c == '"':
                break
            out.append(c)
            i += 1
        self._msg["scan"] = i
        decoded = "".join(out)
        if decoded:
            self.message_text += decoded
        return decoded

    def _parse_slice(self, start: int, end: int) -> Optional[dict]:
        try:
            parsed = json.loads(self.buffer[start:end])
        except Exception:
            return None
        return parsed if isinstance(parsed, dict) else None

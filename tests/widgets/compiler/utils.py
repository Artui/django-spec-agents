from __future__ import annotations

import datetime
from collections.abc import Iterable, Sequence
from typing import Any

from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.toolsets import FunctionToolset

RENDERED = datetime.datetime(2026, 12, 10, 12, tzinfo=datetime.UTC)
ASKED = RENDERED - datetime.timedelta(seconds=5)
READ = {"annotations": {"readOnlyHint": True}}


def user(text: Any) -> list[ModelMessage]:
    return [ModelRequest([UserPromptPart(text)], timestamp=ASKED)]


def called(
    tool: str, result: Any, arguments: Any = None, *, id: str | None = None, **returned: Any
) -> list[ModelMessage]:
    """One call and what it returned, under an id of its own unless told otherwise."""
    id = id or f"{tool}-{arguments}"
    return [
        ModelResponse([ToolCallPart(tool, arguments or {}, id)], timestamp=ASKED),
        ModelRequest([ToolReturnPart(tool, result, id, **returned)], timestamp=ASKED),
    ]


def chat(*messages: list[ModelMessage], rendered: Any = RENDERED) -> list[ModelMessage]:
    """The messages, then the call that drew the widget and its answer."""
    render = ModelResponse([ToolCallPart("draw", {"data": {}}, "render")], timestamp=rendered)
    drawn = ModelRequest([ToolReturnPart("draw", "shown", "render")], timestamp=RENDERED)
    return [message for group in messages for message in group] + [render, drawn]


def tools(*names: str, id: str | None = "tools", metadata: Any = READ) -> FunctionToolset[Any]:
    """A toolset of tools that are never to be called."""
    toolset: FunctionToolset[Any] = FunctionToolset(id=id)
    for name in names:
        toolset.add_function(_uncalled, name=name, metadata=metadata)
    return toolset


def _uncalled() -> None:
    raise AssertionError("a compile makes no tool call")


def draft(
    paths: dict[str, str | tuple[str, list[str]]],
    *,
    calls: Sequence[str] = ("c1",),
    parameters: dict[str, Any] | None = None,
    arguments: Iterable[tuple[str, str, str]] = (),
) -> dict[str, Any]:
    """The arguments of one `try_recipe`; a path that names no calls reads all of `calls`."""
    read = {p: path if isinstance(path, tuple) else (path, calls) for p, path in paths.items()}
    return {
        "paths": [{"pointer": p, "calls": ids, "expr": expr} for p, (expr, ids) in read.items()],
        "parameters": [{"name": n, "value": value} for n, value in (parameters or {}).items()],
        "arguments": [{"call": c, "argument": a, "parameter": p} for c, a, p in arguments],
    }


class Writer:
    """A scripted model: each answer is a draft, several at once, a text or an error.

    `heard` holds the messages of each request, and `info` what the last one offered."""

    def __init__(self, *answers: Any) -> None:
        self._answers = iter(answers)
        self.heard: list[list[ModelMessage]] = []
        self.info: AgentInfo | None = None
        self.model = FunctionModel(self._answer, model_name="scripted")

    async def _answer(self, messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        self.heard.append(messages)
        self.info = info
        answer = next(self._answers)
        if callable(answer):
            answer = await answer()
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, str):
            return ModelResponse([TextPart(answer)])
        drafts = answer if isinstance(answer, list) else [answer]
        return ModelResponse([ToolCallPart("try_recipe", one) for one in drafts])

    def told(self, request: int) -> str:
        """The text of the newest message in the given request, the first being 0."""
        return "\n".join(str(part.content) for part in self.heard[request][-1].parts)

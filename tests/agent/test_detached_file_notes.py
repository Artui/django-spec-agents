from __future__ import annotations

import copy
import time
from typing import Any

import pytest
from pydantic_ai import Tool
from pydantic_ai.capabilities import ProcessHistory
from pydantic_ai.messages import (
    BinaryContent,
    ModelMessage,
    ModelMessagesTypeAdapter,
    ModelRequest,
    ModelResponse,
    TextPart,
    ToolCallPart,
    ToolReturn,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.toolsets import FunctionToolset

from django_spec_agents.agent.agent_factory import build_agent
from django_spec_agents.agent.types.agent_config import AgentConfig
from django_spec_agents.agent.types.agent_deps import AgentDeps
from django_spec_agents.agent.utils import attached_file, read_file_note
from django_spec_agents.registry.tool_registry import ToolRegistry

PDF = b"%PDF-1.4"
OTHER_PDF = b"%PDF-1.7"
_BY_ID = "call read_attachment again with the same id before using them."
_REPEATS = "say so instead of guessing; calling make again repeats what it does."


def _note(name: str = "doc.pdf", *, again: str = _BY_ID, size: int = len(PDF)) -> str:
    return (
        f"[{name}] is a application/pdf file ({size} bytes); its contents were attached when "
        "this tool ran. A later run, such as one that continues after an approval or an answer, "
        f"may not have them. If you cannot see them now, {again}"
    )


def _old_note(name: str = "doc.pdf", *, again: str = "", size: int = len(PDF)) -> str:
    return (
        f"[{name}] is a application/pdf file ({size} bytes); its contents are attached "
        f"to this tool result, for this turn.{again}"
    )


_OLD_BY_ID = " Call read_attachment again with the same id if a later turn needs them."


def _pdf(data: bytes = PDF) -> UserPromptPart:
    return UserPromptPart([BinaryContent(data=data, media_type="application/pdf")])


def _call(tool: str, call_id: str = "c1", args: Any = None) -> ToolCallPart:
    return ToolCallPart(tool, args, tool_call_id=call_id)


def _result(tool: str, content: Any, call_id: str = "c1", **kwargs: Any) -> ToolReturnPart:
    return ToolReturnPart(tool, content, tool_call_id=call_id, **kwargs)


def _history(calls: list[ToolCallPart], *requests: list[Any]) -> list[ModelMessage]:
    return [
        ModelRequest([UserPromptPart("read it")]),
        ModelResponse(list(calls)),
        *(ModelRequest(parts) for parts in requests),
        ModelResponse([TextPart("read")]),
    ]


async def _sent(
    history: list[ModelMessage], *, tools: list[Tool[Any]] | None = None, **config: Any
) -> tuple[list[Any], Any]:
    """Every tool result the model is sent in one more run on ``history``, and that run."""
    seen: list[ModelMessage] = []

    def answer(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        seen[:] = messages
        return ModelResponse([TextPart("ok")])

    toolsets = [FunctionToolset(tools or [])]
    agent = build_agent(
        ToolRegistry(), AgentConfig(model=FunctionModel(answer), toolsets=toolsets, **config)
    )
    result = await agent.run("and now?", message_history=history, deps=AgentDeps(user=None))
    return _results(seen), result


def _results(messages: list[ModelMessage]) -> list[Any]:
    return [
        part.content
        for message in messages
        for part in message.parts
        if isinstance(part, ToolReturnPart)
    ]


@pytest.mark.parametrize("note", [_note(), _old_note(again=_OLD_BY_ID)], ids=["new", "old"])
@pytest.mark.parametrize("args", [{"attachment_id": "a1"}, '{"attachment_id": "a1"}'])
async def test_a_read_attachment_note_without_its_file_says_so_and_names_the_id(
    note: str, args: Any
) -> None:
    history = _history([_call("read_attachment", args=args)], [_result("read_attachment", note)])

    sent, _ = await _sent(history)

    assert sent == [
        "[doc.pdf] is no longer attached. Call read_attachment again with the same id ('a1') "
        "before using its contents."
    ]


@pytest.mark.parametrize("args", [None, "{not json", {"attachment_id": 7}])
async def test_a_call_whose_id_cannot_be_read_still_gets_the_way_back(args: Any) -> None:
    history = _history([_call("read_attachment", args=args)], [_result("read_attachment", _note())])

    sent, _ = await _sent(history)

    assert sent == [
        "[doc.pdf] is no longer attached. Call read_attachment again with the same id "
        "before using its contents."
    ]


async def test_a_selectors_note_without_its_file_says_to_call_it_again() -> None:
    note = _note(again="call fetch again with the same arguments before using them.")

    sent, _ = await _sent(_history([_call("fetch")], [_result("fetch", note)]))

    assert sent == [
        "[doc.pdf] is no longer attached. Call fetch again with the same arguments "
        "before using its contents."
    ]


async def test_a_services_note_without_its_file_does_not_offer_the_call_as_free() -> None:
    sent, _ = await _sent(_history([_call("make")], [_result("make", _note(again=_REPEATS))]))

    assert sent == [
        "[doc.pdf] is no longer attached. Say so instead of guessing; "
        "calling make again repeats what it does."
    ]


@pytest.mark.parametrize(
    ("again", "way_back"),
    [
        (
            "repeat the call that returned it, with the same arguments, before using them.",
            "Repeat the call that returned it, with the same arguments, before using its contents.",
        ),
        (
            "say so instead of guessing; making the call that returned it again "
            "repeats what it does.",
            "Say so instead of guessing; making the call that returned it again "
            "repeats what it does.",
        ),
    ],
    ids=["selector", "service"],
)
async def test_a_note_that_names_no_tool_is_replaced_by_one_that_names_none(
    again: str, way_back: str
) -> None:
    history = _history([_call("run_code")], [_result("run_code", _note(again=again))])

    sent, _ = await _sent(history, tools=[_tool("run_code", {"annotations": _READ_ONLY})])

    assert sent == [f"[doc.pdf] is no longer attached. {way_back}"]


@pytest.mark.parametrize(
    ("called", "named"),
    [("acme_fetch", "acme_fetch"), ("fetch", "fetch"), ("run_code", "fetch")],
    ids=["a prefix", "no prefix", "code"],
)
async def test_a_note_stored_with_the_name_inside_a_prefix_is_replaced_by_the_name_called(
    called: str, named: str
) -> None:
    note = _note(again="call fetch again with the same arguments before using them.")

    sent, _ = await _sent(_history([_call(called)], [_result(called, note)]))

    assert sent == [
        f"[doc.pdf] is no longer attached. Call {named} again with the same arguments "
        "before using its contents."
    ]


_READ_ONLY = {"readOnlyHint": True}


def _tool(name: str, metadata: dict[str, Any] | None) -> Tool[Any]:
    return Tool(lambda: "", name=name, description="A tool.", metadata=metadata)


@pytest.mark.parametrize(
    "tools",
    [
        [],
        [_tool("make", None)],
        [_tool("make", {"annotations": None})],
        [_tool("make", {"annotations": {"readOnlyHint": False}})],
        [_tool("other", {"annotations": {"readOnlyHint": True}})],
    ],
    ids=["not offered", "no metadata", "no annotations", "a service", "another tool"],
)
async def test_an_old_spec_tool_note_of_no_known_selector_suggests_no_call(
    tools: list[Tool[Any]],
) -> None:
    sent, _ = await _sent(_history([_call("make")], [_result("make", _old_note())]), tools=tools)

    assert sent == ["[doc.pdf] is no longer attached. Say so instead of guessing at its contents."]


async def test_an_old_spec_tool_note_of_an_offered_selector_says_to_call_it_again() -> None:
    history = _history([_call("fetch")], [_result("fetch", _old_note())])

    sent, _ = await _sent(history, tools=[_tool("fetch", {"annotations": {"readOnlyHint": True}})])

    assert sent == [
        "[doc.pdf] is no longer attached. Call fetch again with the same arguments "
        "before using its contents."
    ]


async def test_a_note_that_gives_a_way_back_keeps_it_for_a_read_only_tool() -> None:
    history = _history([_call("read_attachment")], [_result("read_attachment", _note())])
    read_only = {"annotations": {"readOnlyHint": True}}

    sent, _ = await _sent(history, tools=[_tool("read_attachment", read_only)])

    assert "with the same id before" in sent[0]


@pytest.mark.parametrize("note", [_note(), _old_note(again=_OLD_BY_ID)], ids=["new", "old"])
@pytest.mark.parametrize("apart", [False, True], ids=["one request", "the next request"])
async def test_a_note_whose_file_is_in_the_request_is_kept(note: str, apart: bool) -> None:
    parts = [_result("read_attachment", note), _pdf()]
    requests = [[part] for part in parts] if apart else [parts]

    sent, _ = await _sent(_history([_call("read_attachment")], *requests))

    assert sent == [note]


async def test_only_the_missing_one_of_two_files_is_marked() -> None:
    calls = [_call("read_attachment", "c1"), _call("read_attachment", "c2")]
    parts = [
        _result("read_attachment", _note("gone.pdf", size=9), "c1"),
        _result("read_attachment", _note("here.pdf"), "c2"),
        _pdf(),
    ]

    sent, _ = await _sent(_history(calls, parts))

    assert sent[0].startswith("[gone.pdf] is no longer attached. ")
    assert sent[1] == _note("here.pdf")


def _file_tool(name: str, data: bytes) -> Tool[Any]:
    def read() -> ToolReturn:
        """Read a file."""
        return attached_file(data, name=f"{name}.pdf", mime="application/pdf", again=_BY_ID)

    return Tool(read, name=name)


async def _two_reads() -> list[ModelMessage]:
    """The stored messages of a run that read two files of one type and one size."""

    def model(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        if _results(messages):
            return ModelResponse([TextPart("read")])
        return ModelResponse([_call("first", "c1"), _call("second", "c2")])

    toolset = FunctionToolset([_file_tool("first", PDF), _file_tool("second", OTHER_PDF)])
    config = AgentConfig(model=FunctionModel(model), toolsets=[toolset])
    result = await build_agent(ToolRegistry(), config).run("go", deps=AgentDeps(user=None))
    return ModelMessagesTypeAdapter.validate_json(result.all_messages_json())


def _without_file(messages: list[ModelMessage], data: bytes) -> list[ModelMessage]:
    kept = copy.deepcopy(messages)
    for message in kept:
        message.parts = [
            part
            for part in message.parts
            if not (isinstance(part, UserPromptPart) and part.content[0] == _pdf(data).content[0])
        ]
    return kept


async def test_a_resume_from_the_snapshot_keeps_both_notes() -> None:
    sent, _ = await _sent(await _two_reads())

    assert sent == [_note("first.pdf"), _note("second.pdf")]


@pytest.mark.parametrize(("gone", "index"), [(PDF, 0), (OTHER_PDF, 1)])
async def test_files_of_one_type_and_size_are_told_apart(gone: bytes, index: int) -> None:
    sent, _ = await _sent(_without_file(await _two_reads(), gone))

    names = ["first.pdf", "second.pdf"]
    assert sent[index].startswith(f"[{names[index]}] is no longer attached. ")
    assert sent[1 - index] == _note(names[1 - index])


async def test_a_file_another_result_carries_does_not_stand_in_for_a_posted_one() -> None:
    """A result the client posted has no file id; its neighbour, run after an approval, has."""
    history = _without_file(await _two_reads(), PDF)
    history[2].parts[0].metadata = None

    sent, _ = await _sent(history)

    assert sent[0].startswith("[first.pdf] is no longer attached. ")
    assert sent[1] == _note("second.pdf")


@pytest.mark.parametrize("metadata", ["a string", {}, {"attached_file": ["a list"]}])
async def test_metadata_without_a_file_id_leaves_the_type_and_size(metadata: Any) -> None:
    result = _result("read_attachment", _note(), metadata=metadata)

    sent, _ = await _sent(_history([_call("read_attachment")], [result, _pdf()]))

    assert sent == [_note()]


async def test_a_file_inside_another_result_is_not_taken_for_the_file() -> None:
    calls = [_call("read_attachment", "c1"), _call("photo", "c2")]
    inside = [BinaryContent(data=PDF, media_type="application/pdf")]
    parts = [_result("read_attachment", _note(), "c1"), _result("photo", inside, "c2")]

    sent, _ = await _sent(_history(calls, parts))

    assert sent[0].startswith("[doc.pdf] is no longer attached. ")


async def test_a_file_read_again_later_does_not_restore_the_first_note() -> None:
    first = _history([_call("read_attachment")], [_result("read_attachment", _note())])
    again = _history(
        [_call("read_attachment", "c2")], [_result("read_attachment", _note(), "c2"), _pdf()]
    )

    sent, _ = await _sent([*first, *again])

    assert sent[0].startswith("[doc.pdf] is no longer attached. ")
    assert sent[1] == _note()


@pytest.mark.parametrize(
    "other",
    [
        BinaryContent(data=PDF, media_type="image/png"),
        BinaryContent(data=PDF + b"x", media_type="application/pdf"),
        "text",
    ],
    ids=["another type", "another size", "text"],
)
async def test_other_content_is_not_taken_for_the_file(other: Any) -> None:
    parts = [_result("read_attachment", _note()), UserPromptPart([other])]

    sent, _ = await _sent(_history([_call("read_attachment")], parts))

    assert sent[0].startswith("[doc.pdf] is no longer attached. ")


@pytest.mark.parametrize(
    "content",
    [
        f"The tool said: {_note()}",
        f"{_note()} Thanks.",
        f"{_old_note()} Thanks.",
        _note(again="call me."),
        "[doc.pdf] is no longer attached.",
        "[doc.pdf] is a application/pdf file (8 bytes); its contents are attached.",
        {"note": _note()},
        [_note()],
    ],
)
async def test_a_result_that_only_resembles_a_note_is_left_alone(content: Any) -> None:
    sent, _ = await _sent(_history([_call("quote")], [_result("quote", content)]))

    assert sent == [content]


async def test_a_note_outside_a_tool_result_is_left_alone() -> None:
    seen: list[ModelMessage] = []

    def answer(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        seen[:] = messages
        return ModelResponse([TextPart("ok")])

    history = [ModelRequest([UserPromptPart(_note())]), ModelResponse([TextPart(_note())])]
    agent = build_agent(ToolRegistry(), AgentConfig(model=FunctionModel(answer)))
    await agent.run("go", message_history=history, deps=AgentDeps(user=None))

    assert [message.parts[0].content for message in seen[:2]] == [_note(), _note()]


async def test_a_file_name_that_holds_brackets_and_newlines_is_kept_whole() -> None:
    name = "a] is a b\n[c"

    sent, _ = await _sent(_history([_call("make")], [_result("make", _old_note(name))]))

    assert sent[0].startswith(f"[{name}] is no longer attached. ")


async def test_the_stored_messages_keep_the_note() -> None:
    history = _history([_call("read_attachment")], [_result("read_attachment", _note())])
    before = ModelMessagesTypeAdapter.dump_json(history)

    sent, result = await _sent(history)

    assert sent != [_note()]
    assert ModelMessagesTypeAdapter.dump_json(history) == before
    assert _results(result.all_messages()) == [_note()]


async def test_a_prompt_that_follows_the_result_directly_is_sent_as_it_is() -> None:
    """A run cut off after the tool ran leaves no response between its result and the prompt."""
    history = _history([_call("make")], [_result("make", _old_note())])[:-1]

    sent, result = await _sent(history)

    assert sent == ["[doc.pdf] is no longer attached. Say so instead of guessing at its contents."]
    assert _results(result.all_messages()) == [_old_note()]
    prompts = [
        p.content for m in result.all_messages() for p in m.parts if type(p) is UserPromptPart
    ]
    assert prompts == ["read it", "and now?"]


async def test_a_file_another_capability_drops_from_the_request_is_missed() -> None:
    history = _history([_call("read_attachment")], [_result("read_attachment", _note()), _pdf()])
    drop = ProcessHistory(lambda messages: _without_file(messages, PDF))

    sent, _ = await _sent(history, capabilities=[drop])

    assert sent[0].startswith("[doc.pdf] is no longer attached. ")


@pytest.mark.parametrize(
    "text",
    [
        _note().replace(f"({len(PDF)} bytes)", f"({'9' * 5000} bytes)"),
        _note().replace(f"({len(PDF)} bytes)", f"({'9' * 20} bytes)"),
        _note("x" * 5000),
        "[" + "] is a " * 5000 + " file (1 bytes); " * 5000,
    ],
    ids=["size-python-refuses", "size-of-no-file", "name-of-no-file", "backtracks"],
)
async def test_a_look_alike_of_no_possible_file_is_left_alone_at_once(text: str) -> None:
    started = time.perf_counter()

    assert read_file_note(text) is None
    assert time.perf_counter() - started < 0.5

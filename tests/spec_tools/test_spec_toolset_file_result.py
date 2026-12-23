from __future__ import annotations

import io
import json
import logging
from dataclasses import replace
from typing import Any

import pytest
from django.core.exceptions import ImproperlyConfigured
from django_service_specs import (
    FilePresenter,
    FileResult,
    SelectorKind,
    SelectorSpec,
    ServiceSpec,
)
from pydantic_ai import Agent, RunContext, ToolFailed
from pydantic_ai.messages import (
    BinaryContent,
    ImageUrl,
    ModelRequest,
    ModelResponse,
    TextPart,
    ToolCallPart,
    ToolReturn,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models.function import FunctionModel
from pydantic_ai.models.test import TestModel
from pydantic_ai.usage import RunUsage
from pydantic_ai_harness import CodeMode

from django_spec_agents import AgentConfig, AgentDeps, ToolRegistry, build_agent
from django_spec_agents.agent.types.attachment_inline_config import AttachmentInlineConfig
from django_spec_agents.spec_tools import SpecToolset
from django_spec_agents.spec_tools.spec_toolset import _enforce_result_bytes
from django_spec_agents.testing import tool_calling_model
from tests.spec_tools.kernel_specs import allow
from tests.tool_retries import tool_answers

PNG = b"\x89PNG\r\n\x1a\n" + bytes(range(256)) * 4
CEILING = AttachmentInlineConfig().max_bytes


def _file_spec(produce: Any, content_type: str | None = "text/plain") -> ServiceSpec:
    def make(user):
        """Make a file."""
        return produce()

    presenter = None if content_type is None else FilePresenter(content_type)
    return ServiceSpec(service=make, presenter=presenter, permissions=allow(), atomic=False)


async def _run(spec: ServiceSpec, **toolset_kwargs: Any) -> Any:
    toolset = SpecToolset({"make": spec}, **toolset_kwargs)
    agent = Agent(tool_calling_model("make"), deps_type=AgentDeps, toolsets=[toolset])
    return await agent.run("go", deps=AgentDeps(user="alice"))


def _answer(result: Any) -> Any:
    (part,) = tool_answers(result.all_messages())
    return part.content


def _attached(result: Any) -> list[BinaryContent]:
    return [
        item
        for message in result.all_messages()
        if isinstance(message, ModelRequest)
        for part in message.parts
        if isinstance(part, UserPromptPart) and not isinstance(part.content, str)
        for item in part.content
        if isinstance(item, BinaryContent)
    ]


def _attached_note(way_back: str) -> str:
    return (
        f"[chart.png] is a image/png file ({len(PNG)} bytes); its contents were attached "
        "when this tool ran. A later run, such as one that continues after an approval or an "
        f"answer, may not have them. If you cannot see them now, {way_back}"
    )


_SERVICE_WAY_BACK = "say so instead of guessing; calling make again repeats what it does."


class _Closing(io.BytesIO):
    def __init__(self, data: bytes) -> None:
        super().__init__(data)
        self.reads = 0

    def read(self, size: int | None = -1) -> bytes:
        self.reads += 1
        return super().read(size)


async def test_a_text_file_within_the_ceiling_is_its_text():
    text = 'line "one"\nline two\n'
    result = await _run(_file_spec(lambda: FileResult(text.encode(), "notes.txt")))

    assert _answer(result) == text
    assert _attached(result) == []


async def test_a_service_tools_attached_file_note_says_calling_it_again_repeats_it():
    spec = _file_spec(lambda: FileResult(PNG, "chart.png"), content_type="image/png")
    result = await _run(spec)

    assert _answer(result) == _attached_note(_SERVICE_WAY_BACK)
    (attached,) = _attached(result)
    assert attached.data == PNG
    assert attached.media_type == "image/png"


async def test_a_selector_tools_attached_file_note_names_the_tool_to_call_again():
    spec = SelectorSpec(
        selector=lambda user: FileResult(PNG, "chart.png"),
        kind=SelectorKind.RETRIEVE,
        presenter=FilePresenter("image/png"),
        permissions=allow(),
    )
    toolset = SpecToolset({"fetch_chart": spec})
    agent = Agent(tool_calling_model("fetch_chart"), deps_type=AgentDeps, toolsets=[toolset])
    result = await agent.run("go", deps=AgentDeps(user="alice"))

    assert _answer(result) == _attached_note(
        "call fetch_chart again with the same arguments before using them."
    )
    (attached,) = _attached(result)
    assert attached.data == PNG


def _chart(user):
    """Draw a chart."""
    return FileResult(PNG, "chart.png")


def _chart_spec(kind: str) -> SelectorSpec | ServiceSpec:
    shared = {"presenter": FilePresenter("image/png"), "permissions": allow()}
    if kind == "selector":
        return SelectorSpec(selector=_chart, kind=SelectorKind.RETRIEVE, **shared)
    return ServiceSpec(service=_chart, atomic=False, **shared)


_NAMED = {
    "selector": "call {} again with the same arguments before using them.",
    "service": "say so instead of guessing; calling {} again repeats what it does.",
}
_UNNAMED = {
    "selector": "repeat the call that returned it, with the same arguments, before using them.",
    "service": (
        "say so instead of guessing; making the call that returned it again repeats what it does."
    ),
}


@pytest.mark.parametrize("kind", ["selector", "service"])
@pytest.mark.parametrize("wrapper", ["prefixed", "prefixed twice", "renamed"])
async def test_the_note_names_the_tool_as_the_model_called_it(kind: str, wrapper: str):
    toolset = SpecToolset({"chart": _chart_spec(kind)})
    offered, called = {
        "prefixed": (toolset.prefixed("acme"), "acme_chart"),
        "prefixed twice": (toolset.prefixed("acme").prefixed("eu"), "eu_acme_chart"),
        "renamed": (toolset.renamed({"draw": "chart"}), "draw"),
    }[wrapper]
    agent = Agent(tool_calling_model(called), deps_type=AgentDeps, toolsets=[offered])

    result = await agent.run("go", deps=AgentDeps(user="alice"))

    assert _answer(result) == _attached_note(_NAMED[kind].format(called))


async def test_a_call_id_used_before_names_the_tool_of_the_call_being_answered():
    toolset = SpecToolset({"chart": _chart_spec("selector")}).prefixed("acme")

    def model(messages: list[Any], info: Any) -> ModelResponse:
        done = len(tool_answers(messages)) == 2
        call = ToolCallPart("acme_chart", {}, tool_call_id="c1")
        return ModelResponse([TextPart("ok")] if done else [TextPart("Drawing."), call])

    history = [
        ModelRequest([UserPromptPart("go")]),
        ModelResponse([ToolCallPart("other", {}, tool_call_id="c1")]),
        ModelRequest([ToolReturnPart("other", "done", tool_call_id="c1")]),
        ModelResponse([TextPart("ok")]),
    ]
    agent = Agent(FunctionModel(model), deps_type=AgentDeps, toolsets=[toolset])
    result = await agent.run("draw", message_history=history, deps=AgentDeps(user="alice"))

    assert tool_answers(result.all_messages())[-1].content == _attached_note(
        _NAMED["selector"].format("acme_chart")
    )


@pytest.mark.parametrize("kind", ["selector", "service"])
async def test_a_call_that_code_made_gets_a_note_that_names_no_tool(kind: str):
    """The run's messages hold ``run_code``, and running that again repeats the whole snippet."""
    toolset = SpecToolset({"chart": _chart_spec(kind)}).prefixed("acme")
    agent = Agent(
        tool_calling_model("run_code", {"code": "await acme_chart()"}),
        deps_type=AgentDeps,
        toolsets=[toolset],
        capabilities=[CodeMode()],
    )

    result = await agent.run("go", deps=AgentDeps(user="alice"))

    assert _answer(result) == _attached_note(_UNNAMED[kind])


async def test_a_context_that_carries_no_messages_gets_a_note_that_names_no_tool():
    """Inside a durable unit, reading ``ctx.messages`` raises."""
    toolset = SpecToolset({"chart": _chart_spec("selector")})
    ctx = RunContext(
        deps=AgentDeps(user="alice"), model=TestModel(), usage=RunUsage(), tool_name="chart"
    )
    tools = await toolset.get_tools(ctx)
    del ctx.__dict__["messages"]

    returned = await toolset.call_tool("chart", {}, ctx, tools["chart"])

    assert returned.return_value == _attached_note(_UNNAMED["selector"])


@pytest.mark.parametrize(
    ("kind", "way_back"),
    [
        (
            "selector",
            "Call {} again with the same arguments before using its contents.",
        ),
        ("service", "Say so instead of guessing; calling {} again repeats what it does."),
    ],
)
@pytest.mark.parametrize("prefix", [None, "acme"])
async def test_a_later_run_without_the_file_reads_that_it_is_gone(
    kind: str, way_back: str, prefix: str | None
):
    toolset: Any = SpecToolset({"chart": _chart_spec(kind)})
    called = "chart"
    if prefix is not None:
        toolset, called = toolset.prefixed(prefix), f"{prefix}_chart"
    sent: list[Any] = []

    def model(messages: list[Any], info: Any) -> ModelResponse:
        sent[:] = [part.content for part in tool_answers(messages)]
        return ModelResponse([TextPart("ok") if sent else ToolCallPart(called, {})])

    agent = build_agent(
        ToolRegistry(),
        AgentConfig(model=FunctionModel(model), toolsets=[toolset]),
    )
    first = await agent.run("go", deps=AgentDeps(user="alice"))
    note = _answer(first)
    assert sent == [note]
    posted = [
        replace(message, parts=[p for p in message.parts if not _holds_a_file(p)])
        for message in first.all_messages()
    ]

    await agent.run("and now?", message_history=posted, deps=AgentDeps(user="alice"))

    assert sent == [f"[chart.png] is no longer attached. {way_back.format(called)}"]


def _holds_a_file(part: Any) -> bool:
    return isinstance(part, UserPromptPart) and not isinstance(part.content, str)


async def test_a_file_over_the_ceiling_is_a_one_line_manifest():
    data = b"x" * (CEILING + 1)
    result = await _run(_file_spec(lambda: FileResult(data, "big.txt")))

    assert _answer(result) == (
        f"[big.txt] is a text/plain file ({CEILING + 1} bytes), over the {CEILING}-byte "
        "limit for returning a file's contents; it was described rather than read."
    )
    assert _attached(result) == []


async def test_a_media_file_of_unknown_size_over_the_ceiling_is_read_no_further_than_it():
    chunks = iter([b"\x89PNG" + b"x" * CEILING, b"never read"])
    result = await _run(_file_spec(lambda: FileResult(chunks, "big.png"), content_type="image/png"))

    assert _answer(result) == (
        f"[big.png] is a image/png file (at least {CEILING + 1} bytes), over the "
        f"{CEILING}-byte limit for attaching a file's contents; it was described rather "
        "than attached."
    )
    assert next(chunks) == b"never read"


async def test_a_file_of_a_type_the_model_cannot_read_is_closed_unread():
    handle = _Closing(b"PK\x03\x04")
    result = await _run(
        _file_spec(lambda: FileResult(handle, "a.zip"), content_type="application/zip")
    )

    assert _answer(result) == (
        "[a.zip] is a application/zip file (size unknown); its content is not text "
        "and was not inlined."
    )
    assert handle.reads == 0
    assert handle.closed


async def test_a_textual_type_that_does_not_decode_is_described_by_its_length():
    result = await _run(_file_spec(lambda: FileResult(b"\xff\xfe", "bad.txt")))

    assert _answer(result) == (
        "[bad.txt] is a text/plain file (2 bytes); its content is not text and was not inlined."
    )


async def test_a_file_with_no_type_is_described_as_binary():
    result = await _run(_file_spec(lambda: FileResult(b"abc", "blob"), content_type=None))

    assert _answer(result) == (
        "[blob] is a binary file (3 bytes); its content is not text and was not inlined."
    )


async def test_the_byte_ceiling_measures_a_text_file_by_its_length_not_its_json():
    text = '"\n' * 20
    assert len(text.encode()) <= 40 < len(json.dumps(text))
    result = await _run(_file_spec(lambda: FileResult(text.encode(), "q.txt")), max_result_bytes=40)

    assert _answer(result) == text


async def test_the_byte_ceiling_measures_a_media_file_by_its_bytes_not_their_repr():
    spec = _file_spec(lambda: FileResult(PNG, "chart.png"), content_type="image/png")
    ceiling = len(PNG) + len(_attached_note(_SERVICE_WAY_BACK))
    assert (
        len(
            json.dumps(
                ToolReturn("", content=[BinaryContent(data=PNG, media_type="image/png")]),
                default=str,
            )
        )
        > ceiling
    )
    result = await _run(spec, max_result_bytes=ceiling)

    assert _attached(result)[0].data == PNG


async def test_a_media_file_whose_note_tips_it_over_the_ceiling_is_described_not_refused():
    spec = _file_spec(lambda: FileResult(PNG, "chart.png"), content_type="image/png")
    result = await _run(spec, max_result_bytes=len(PNG))

    (part,) = tool_answers(result.all_messages())
    assert part.outcome == "success"
    assert part.content == (
        f"[chart.png] is a image/png file ({len(PNG)} bytes), over this tool's {len(PNG)}-byte "
        "ceiling on one result; it was described rather than attached."
    )
    assert _attached(result) == []


def _bound(payload: Any, max_bytes: int) -> Any:
    return _enforce_result_bytes(payload, max_bytes=max_bytes, label="t", extra={})


def test_a_raw_file_is_measured_by_its_declared_size():
    file = FileResult(b"abcd", "a.bin")
    assert _bound(file, 4) is file
    assert _bound(file, 3) == (
        "[a.bin] is a binary file (4 bytes), over this tool's 3-byte ceiling on one result; "
        "it was described rather than attached."
    )


def test_a_raw_file_of_unknown_size_is_read_up_to_the_ceiling():
    kept = _bound(FileResult(iter([b"ab", b"cd"]), "a.bin"), 4)
    assert (kept.content, kept.size) == (b"abcd", 4)
    assert "(at least 4 bytes), over this tool's 3-byte ceiling" in _bound(
        FileResult(iter([b"ab", b"cd"]), "a.bin"), 3
    )


@pytest.mark.parametrize(
    ("payload", "size"),
    [
        (ToolReturn("é"), 2),
        (ToolReturn({"a": 1}), len('{"a": 1}')),
        (ToolReturn("", content="é"), 2),
        (ToolReturn("", content=[BinaryContent(data=b"abc", media_type="image/png"), "é"]), 5),
        (
            ToolReturn("", content=[ImageUrl(url="https://x.test/a.png")]),
            len(json.dumps(ImageUrl(url="https://x.test/a.png"), default=str)),
        ),
    ],
)
def test_a_tool_return_is_measured_part_by_part(payload: ToolReturn, size: int):
    assert _bound(payload, size) is payload
    with pytest.raises(ToolFailed, match=f"This result was {size} bytes"):
        _bound(payload, size - 1)


def _rows():
    """Rows."""
    return []


def test_a_file_spec_the_kernel_refuses_is_refused_at_registration_naming_the_tool():
    spec = SelectorSpec(
        selector=_rows,
        kind=SelectorKind.LIST,
        presenter=FilePresenter("text/csv", filename="rows.csv"),
        permissions=allow(),
    )
    with pytest.raises(ImproperlyConfigured, match="SpecToolset tool 'export'.*list of rows"):
        SpecToolset({"export": spec})


MIB = 1024 * 1024
PDF_MIB = b"%PDF" + b"x" * (MIB - 4)


def _over_inline(name: str, mime: str, size: int, limit: int) -> str:
    verb = ("returning", "read") if mime.startswith("text/") else ("attaching", "attached")
    return (
        f"[{name}] is a {mime} file ({size} bytes), over the {limit}-byte limit for "
        f"{verb[0]} a file's contents; it was described rather than {verb[1]}."
    )


def _over_ceiling(name: str, mime: str, size: str, ceiling: int) -> str:
    verb = "read" if mime.startswith("text/") else "attached"
    return (
        f"[{name}] is a {mime} file ({size}), over this tool's {ceiling}-byte ceiling on "
        f"one result; it was described rather than {verb}."
    )


@pytest.mark.parametrize(
    ("mime", "data"),
    [("application/pdf", b"%PDF" + b"x" * 1_000_005), ("text/plain", b"x" * 1_000_000)],
)
async def test_a_file_over_the_tools_ceiling_is_described_not_refused(mime: str, data: bytes):
    spec = _file_spec(lambda: FileResult(data, "big"), content_type=mime)
    result = await _run(spec, max_result_bytes=256_000)

    (part,) = tool_answers(result.all_messages())
    assert part.outcome == "success"
    assert part.content == _over_ceiling("big", mime, f"{len(data)} bytes", 256_000)
    assert _attached(result) == []


async def test_a_configured_inline_limit_governs_a_spec_file():
    text = "x" * (5 * MIB)
    spec = _file_spec(lambda: FileResult(text.encode(), "big.txt"))
    result = await _run(spec, attachment_inline=AttachmentInlineConfig(max_bytes=10 * MIB))

    assert _answer(result) == text


async def test_a_configured_media_allowlist_governs_a_spec_file():
    spec = _file_spec(lambda: FileResult(PNG, "chart.png"), content_type="image/png")
    result = await _run(spec, attachment_inline=AttachmentInlineConfig(media_types=frozenset()))

    assert _answer(result) == (
        f"[chart.png] is a image/png file ({len(PNG)} bytes); its content is not text and was "
        "not inlined."
    )
    assert _attached(result) == []


def _sizes(*limits: int) -> list[int]:
    return sorted({size for limit in limits for size in (limit - 200, limit - 1, limit, limit + 1)})


@pytest.mark.parametrize("mime", ["application/pdf", "text/plain"])
@pytest.mark.parametrize(
    ("inline", "ceiling"), [(4000, 2000), (2000, 4000), (3000, 3000), (3000, None)]
)
async def test_a_file_under_the_limit_that_fires_never_fares_worse_than_a_larger_one(
    mime: str, inline: int, ceiling: int | None
):
    described: list[int] = []
    for size in _sizes(inline, *([] if ceiling is None else [ceiling])):
        data = (b"%PDF" if mime == "application/pdf" else b"xxxx") + b"x" * (size - 4)
        result = await _run(
            _file_spec(lambda data=data: FileResult(data, "f"), content_type=mime),
            max_result_bytes=ceiling,
            attachment_inline=AttachmentInlineConfig(max_bytes=inline),
        )
        (part,) = tool_answers(result.all_messages())
        assert part.outcome == "success"
        inlined = part.content == data.decode() or bool(_attached(result))
        if not inlined:
            if ceiling is not None and (ceiling < inline or size <= inline):
                assert part.content == _over_ceiling("f", mime, f"{size} bytes", ceiling)
            else:
                assert part.content == _over_inline("f", mime, size, inline)
            described.append(size)
        else:
            assert not described, f"{size} bytes inlined after {described} were described"
    assert described


async def test_render_output_is_handed_the_tools_ceiling():
    seen: list[int | None] = []

    class Recording(SpecToolset):
        def render_output(self, spec, result, *, ctx, projection, max_bytes):
            seen.append(max_bytes)
            return super().render_output(
                spec, result, ctx=ctx, projection=projection, max_bytes=max_bytes
            )

    toolset = Recording(
        {"make": _file_spec(lambda: FileResult(b"hi", "a.txt"))},
        max_result_bytes=900,
        tool_max_result_bytes={"make": 700},
    )
    agent = Agent(tool_calling_model("make"), deps_type=AgentDeps, toolsets=[toolset])
    result = await agent.run("go", deps=AgentDeps(user="alice"))

    assert seen == [700]
    assert _answer(result) == "hi"


def test_a_raw_file_over_the_ceiling_is_described_and_closed():
    handle = _Closing(b"abcd")
    assert _bound(FileResult(handle, "a.pdf", "application/pdf", size=4), 3) == _over_ceiling(
        "a.pdf", "application/pdf", "4 bytes", 3
    )
    assert handle.closed
    assert _bound(FileResult(iter([b"ab", b"cd"]), "a.txt", "text/plain"), 3) == _over_ceiling(
        "a.txt", "text/plain", "at least 4 bytes", 3
    )


@pytest.mark.parametrize("ceiling", [64, 120])
async def test_a_note_longer_than_the_ceiling_is_still_a_success_not_a_refusal(ceiling: int):
    spec = _file_spec(lambda: FileResult(b"x" * 500, "notes.txt"))
    result = await _run(spec, max_result_bytes=ceiling)

    (part,) = tool_answers(result.all_messages())
    assert part.outcome == "success"
    assert part.content == _over_ceiling("notes.txt", "text/plain", "500 bytes", ceiling)
    assert len(part.content) > ceiling


@pytest.mark.parametrize("ceiling", [64, 120])
def test_a_raw_file_note_longer_than_the_ceiling_is_returned_not_refused(ceiling: int):
    note = _bound(FileResult(b"x" * 500, "notes.txt", "text/plain"), ceiling)
    assert note == _over_ceiling("notes.txt", "text/plain", "500 bytes", ceiling)
    assert len(note) > ceiling


@pytest.mark.parametrize(
    ("name", "mime", "inline"),
    [
        ("notes.txt", "text/plain", AttachmentInlineConfig(max_bytes=50)),
        ("quarterly-report-archive.zip", "application/zip", AttachmentInlineConfig()),
    ],
)
async def test_a_limit_or_unread_note_longer_than_the_ceiling_is_a_success(
    name: str, mime: str, inline: AttachmentInlineConfig, caplog: pytest.LogCaptureFixture
):
    spec = _file_spec(lambda: FileResult(b"x" * 200, name), content_type=mime)
    with caplog.at_level(logging.WARNING, logger="django_spec_agents.spec_tools"):
        result = await _run(spec, max_result_bytes=100, attachment_inline=inline)

    (part,) = tool_answers(result.all_messages())
    assert part.outcome == "success"
    assert len(part.content) > 100
    assert "ceiling" not in part.content
    assert not [r for r in caplog.records if "Result bound exceeded" in r.getMessage()]


async def test_a_file_described_over_the_ceiling_is_logged_with_the_run_correlation(caplog):
    spec = _file_spec(lambda: FileResult(b"x" * 500, "notes.txt"))
    with caplog.at_level(logging.WARNING, logger="django_spec_agents.spec_tools"):
        result = await _run(spec, max_result_bytes=200)

    (record,) = [r for r in caplog.records if "Result bound exceeded" in r.getMessage()]
    assert record.levelno == logging.WARNING
    assert record.run_id == result.run_id
    assert record.tool_call_id


def test_a_raw_file_described_over_the_ceiling_is_logged_with_the_extra(caplog):
    with caplog.at_level(logging.WARNING, logger="django_spec_agents.spec_tools"):
        _enforce_result_bytes(
            FileResult(b"x" * 500, "notes.txt", "text/plain"),
            max_bytes=200,
            label="make",
            extra={"run_id": "run-raw"},
        )

    (record,) = [r for r in caplog.records if "Result bound exceeded" in r.getMessage()]
    assert record.run_id == "run-raw"
    assert "'make'" in record.getMessage()


async def test_a_file_within_the_ceiling_logs_nothing(caplog):
    spec = _file_spec(lambda: FileResult(b"hi", "a.txt"))
    with caplog.at_level(logging.WARNING, logger="django_spec_agents.spec_tools"):
        await _run(spec, max_result_bytes=200)

    assert not [r for r in caplog.records if "Result bound exceeded" in r.getMessage()]

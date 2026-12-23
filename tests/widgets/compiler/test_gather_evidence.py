from __future__ import annotations

import asyncio
import datetime
import time
from typing import Any

import pytest
from pydantic_ai.messages import (
    ModelMessagesTypeAdapter,
    ModelRequest,
    ModelResponse,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.tools import ToolDefinition
from pydantic_ai.toolsets import ExternalToolset, FunctionToolset, PrefixedToolset

from django_spec_agents import AgentDeps, ToolGuard, ToolGuardConfig, ToolRegistry
from django_spec_agents.types.connector_metadata_key import CONNECTOR_METADATA_KEY
from django_spec_agents.widgets import offered_tools as offered_tools_module
from django_spec_agents.widgets.compiler.gather_evidence import gather_evidence
from django_spec_agents.widgets.compiler.types.evidence import Evidence
from tests.widgets.compiler.utils import ASKED, READ, RENDERED, called, chat, tools, user


async def _gather(messages: Any, data: Any = None, **options: Any) -> Evidence:
    names = ["a", "b", "draw"]
    return await gather_evidence(
        messages,
        options.pop("render", "render"),
        data,
        **{
            "toolsets": [tools(*names)],
            "deps": AgentDeps(user="saver"),
            "guard": None,
            "read_only_tools": (),
            "client_tools": (),
            "call_limit": 8,
            **options,
        },
    )


def _kept(evidence: Evidence) -> list[tuple[str, Any]]:
    return [(call.tool, evidence.results[call.id]) for call in evidence.calls]


async def test_every_call_of_the_renders_own_turn_is_kept_in_order() -> None:
    evidence = await _gather(
        chat(user("The ask"), called("a", [1], {"x": 1}), called("b", {"y": [2]}), called("a", 3))
    )

    assert [(c.id, c.tool, c.arguments, c.toolset) for c in evidence.calls] == [
        ("c1", "a", {"x": 1}, "tools"),
        ("c2", "b", {}, "tools"),
        ("c3", "a", {}, "tools"),
    ]
    assert evidence.results == {"c1": [1], "c2": {"y": [2]}, "c3": 3}
    assert (evidence.ask, evidence.rendered_at) == ("The ask", RENDERED)


async def test_an_earlier_turns_call_is_kept_only_where_the_data_shows_what_it_answered() -> None:
    messages = chat(
        user("3 back"),
        called("a", "Blue Harbour", {"turn": 3}),
        user("2 back"),
        called("a", ["Blue Harbour"], {"turn": 2}),
        user("1 back"),
        called("a", {"n": 41}, {"turn": 1}),
        called("b", {"n": 42}, {"turn": 1}),
        user("now"),
        called("b", 1),
    )

    evidence = await _gather(messages, {"who": ["Blue Harbour"], "n": 42})

    assert [call.arguments for call in evidence.calls] == [{"turn": 2}, {"turn": 1}, {}]
    assert evidence.ask == "now"


async def test_the_texts_and_numbers_of_every_result_read_are_kept_the_dropped_calls_too() -> None:
    messages = chat(
        user("3 back"),
        called("a", {"old": "Older Mills", "no": "ab"}),
        user("now"),
        called("a", ["Blue Harbour", 41], {"n": 1}),
        called("gone", {"who": "Quiet Mills", "Key Only": 77}),
        called("a", "x" * 200_001, {"n": 2}),
        called("a", "Failed Inc", {"n": 3}, outcome="failed"),
    )

    evidence = await _gather(messages, ["Blue Harbour"])

    assert [call.arguments for call in evidence.calls] == [{"n": 1}]
    assert evidence.strings == {"Blue Harbour", "Quiet Mills", "x" * 200_001, "Older Mills"}
    assert evidence.figures == {41, 77}


@pytest.mark.parametrize("shared", [True, None, 0, 9, 3.0, "ab", "  a  "])
async def test_a_value_shared_by_chance_keeps_no_earlier_call(shared: Any) -> None:
    messages = chat(user("before"), called("a", [shared]), user("now"))

    assert (await _gather(messages, {"value": shared})).calls == ()


@pytest.mark.parametrize("shared", [10, -10, 0.5, "abc"])
async def test_a_telling_value_keeps_one(shared: Any) -> None:
    messages = chat(user("before"), called("a", [shared]), user("now"))

    assert _kept(await _gather(messages, {"value": shared})) == [("a", [shared])]


async def test_a_prompt_a_tool_returned_starts_no_turn() -> None:
    messages = chat(user(["Look", "here"]), called("a", 1))
    messages[2].parts.append(UserPromptPart("a file the tool read"))

    evidence = await _gather(messages)

    assert (_kept(evidence), evidence.ask) == ([("a", 1)], "Look\nhere")


@pytest.mark.parametrize("outcome", ["failed", "denied", "interrupted", "retried"])
async def test_a_call_that_did_not_succeed_is_no_candidate(outcome: Any) -> None:
    messages = chat(user("now"), called("a", "no", outcome=outcome), called("b", 1))

    assert _kept(await _gather(messages)) == [("b", 1)]


async def test_a_call_with_no_result_takes_none_from_a_later_one_with_its_id() -> None:
    lost = ModelResponse([ToolCallPart("a", {"lost": True}, "same")], timestamp=ASKED)

    evidence = await _gather(chat(user("now"), [lost], called("a", 1, id="same")))

    assert [call.arguments for call in evidence.calls] == [{}]


async def test_a_repeated_call_counts_once_with_its_latest_result() -> None:
    once, again = {"x": 1, "y": 2}, {"y": 2, "x": 1}
    messages = chat(
        user("now"), called("a", "old", once), called("b", 1), called("a", "new", again)
    )

    assert _kept(await _gather(messages)) == [("b", 1), ("a", "new")]


async def test_the_tool_that_draws_is_never_a_candidate() -> None:
    messages = chat(user("now"), called("draw", "shown", id="an earlier widget"), called("a", 1))

    assert _kept(await _gather(messages)) == [("a", 1)]


async def test_a_call_made_beside_the_render_or_after_it_is_none() -> None:
    messages = chat(user("now"), called("a", 1))
    messages[-2].parts.insert(0, ToolCallPart("b", {}, "beside"))
    messages[-1].parts.append(ToolReturnPart("b", 2, "beside"))

    assert _kept(await _gather([*messages, *called("a", 3, {"after": 1})])) == [("a", 1)]


async def test_a_transcript_without_the_render_has_no_calls(
    caplog: pytest.LogCaptureFixture,
) -> None:
    evidence = await _gather(chat(user("now"), called("a", 1)), render="another")

    assert (evidence.calls, evidence.rendered_at, evidence.ask) == ((), None, "")
    assert "holds no render call 'another'" in caplog.text


async def test_the_twenty_nearest_calls_are_kept() -> None:
    made = [called("a", number, {"n": number}) for number in range(22)]

    assert [value for _, value in _kept(await _gather(chat(user("now"), *made)))] == [*range(2, 22)]


async def test_a_higher_limit_keeps_more_calls_but_no_more_than_two_hundred_kilobytes() -> None:
    small = [called("a", number, {"n": number}) for number in range(60)]
    large = [called("a", "x" * 9_998, {"n": number}) for number in range(60)]

    assert len((await _gather(chat(user("now"), *small), call_limit=50)).calls) == 50
    assert len((await _gather(chat(user("now"), *large), call_limit=50)).calls) == 20
    assert len((await _gather(chat(user("now"), *small), call_limit=21)).calls) == 21


@pytest.mark.parametrize(
    ("nearest", "kept"), [("z" * 99_995, 3), ("z" * 99_996, 2), ("é" * 49_997 + "z", 3)]
)
async def test_the_nearest_results_that_fit_two_hundred_kilobytes_are_kept(
    nearest: str, kept: int
) -> None:
    messages = chat(
        user("now"),
        called("a", "x", {"n": 1}),
        called("a", "é" * 60_000, {"n": 2}),
        called("a", "y" * 99_998, {"n": 3}),
        called("b", nearest),
    )

    evidence = await _gather(messages)

    assert [value[0] for _, value in _kept(evidence)] == ["x", "y", nearest[0]][-kept:]


async def test_a_result_is_encoded_as_a_replay_encodes_it() -> None:
    messages = chat(
        user("now"), called("a", {"on": datetime.date(2026, 12, 10), 1: (2, float("nan"))})
    )

    assert _kept(await _gather(messages)) == [("a", {"on": "2026-12-10", "1": [2, None]})]


async def test_a_call_that_is_not_json_is_left_out(caplog: pytest.LogCaptureFixture) -> None:
    broken = called("a", 1, id="broken")
    broken[0].parts[0].args = '{"x": '
    listed = called("a", 2, id="listed")
    listed[0].parts[0].args = "[1]"
    messages = chat(
        user("now"),
        broken,
        listed,
        called("a", object(), {"n": 1}),
        called("a", 1, {"n": float("inf")}),
        called("b", 5),
    )

    assert _kept(await _gather(messages)) == [("b", 5)]
    assert caplog.text.count("The call to 'a' is not JSON") == 4


async def test_a_tool_that_declares_no_read_is_left_out_unless_the_host_names_it() -> None:
    messages = chat(user("now"), called("a", 1))
    options = {"toolsets": [tools("a", metadata=None)]}

    assert (await _gather(messages, **options)).calls == ()
    assert _kept(await _gather(messages, **options, read_only_tools={"a"})) == [("a", 1)]


async def test_a_tool_the_guard_asks_about_is_left_out() -> None:
    config = ToolGuardConfig(require_approval=frozenset({"a"}))
    guard = ToolGuard(ToolRegistry(), config=config)

    evidence = await _gather(chat(user("now"), called("a", 1), called("b", 2)), guard=guard)

    assert _kept(evidence) == [("b", 2)]


async def test_a_tool_no_toolset_offers_under_one_id_is_left_out() -> None:
    messages = chat(user("now"), called("a", 1), called("b", 2), called("c", 3))
    toolsets = [tools("a", id="twice"), tools("z", id="twice"), tools("b", id=None), tools("c")]

    assert _kept(await _gather(messages, toolsets=toolsets)) == [("c", 3)]


async def test_a_toolset_inside_a_wrapper_is_named_by_its_leaf() -> None:
    wrapped = PrefixedToolset(tools("read", id="leaf"), "crm")

    evidence = await _gather(chat(user("now"), called("crm_read", 1)), toolsets=[wrapped])

    assert [(call.tool, call.toolset) for call in evidence.calls] == [("crm_read", "leaf")]


def _connector(prefix: str, id: str) -> FunctionToolset[Any]:
    metadata = {"annotations": {"readOnlyHint": True}, CONNECTOR_METADATA_KEY: {"prefix": prefix}}
    return tools(f"{prefix}__search", id=id, metadata=metadata)


async def test_a_tool_of_another_connector_is_no_stand_in_for_one_that_is_down() -> None:
    messages = chat(user("now"), called("github__search", 1), called("jira__search", 2))
    jira, same = _connector("jira", "jira"), tools("github__search", id="github")

    assert [c.toolset for c in (await _gather(messages, toolsets=[jira])).calls] == ["jira"]
    assert [c.toolset for c in (await _gather(messages, toolsets=[jira, same])).calls] == [
        "github",
        "jira",
    ]


async def test_a_browsers_tool_is_a_client_call_where_the_host_lets_it_refresh() -> None:
    messages = chat(user("now"), called("pick", 1), called("seen", 2), called("wiped", 3))
    definitions = [
        ToolDefinition(name="seen", metadata={"annotations": {"readOnlyHint": True}}),
        ToolDefinition(name="wiped"),
    ]
    browser = ExternalToolset(definitions, id="browser")

    evidence = await _gather(messages, toolsets=[browser], client_tools=["pick"])

    assert [(call.tool, call.side, call.toolset) for call in evidence.calls] == [
        ("pick", "client", None),
        ("seen", "client", "browser"),
    ]


class _Session(FunctionToolset[Any]):
    """A toolset with a session: it counts its openings and closings, and may fail or stall."""

    def __init__(self, id: str, fails: str = "", tool: str | None = None) -> None:
        super().__init__(id=id)
        self.add_function(lambda: None, name=tool or id, metadata=READ)
        self.opened = self.closed = 0
        self.tasks: list[asyncio.Task[Any] | None] = []
        self._fails = fails

    async def __aenter__(self) -> _Session:
        self.opened += 1
        self.tasks.append(asyncio.current_task())
        if self._fails == "hangs":
            _LIMITS[asyncio.current_task()].reschedule(asyncio.get_running_loop().time())
            await asyncio.Event().wait()
        if self._fails == "stalls":
            await asyncio.Event().wait()
        if self._fails == "slow":
            await asyncio.sleep(0.05)
        if self._fails == "opening":
            raise OSError("no server")
        return self

    async def get_tools(self, ctx: Any) -> Any:
        if self._fails == "listing":
            await asyncio.Event().wait()
        return await super().get_tools(ctx)

    async def __aexit__(self, *args: Any) -> None:
        self.closed += 1
        self.tasks.append(asyncio.current_task())
        if self._fails == "closing":
            raise OSError("no goodbye")


_LIMITS: dict[asyncio.Task[Any] | None, asyncio.Timeout] = {}


async def test_a_toolset_that_fails_costs_its_own_calls_alone(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    real, seconds = asyncio.timeout, []

    def endless(after: float) -> asyncio.Timeout:
        seconds.append(after)
        _LIMITS[asyncio.current_task()] = real(None)
        return _LIMITS[asyncio.current_task()]

    monkeypatch.setattr(asyncio, "timeout", endless)
    toolsets = [_Session("down", "opening"), _Session("slow", "hangs"), _Session("rude", "closing")]
    messages = chat(user("now"), *[called(name, 1) for name in ["down", "slow", "rude", "a"]])

    evidence = await _gather(messages, toolsets=[*toolsets, tools("a")])

    assert [call.tool for call in evidence.calls] == ["rude", "a"]
    assert seconds == [10.0] * 4
    for toolset in toolsets:
        assert f"Toolset '{toolset.id}' could not list its tools" in caplog.text


async def test_toolsets_are_listed_together_so_hung_ones_cost_one_limit_not_six(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(offered_tools_module, "_TOOLSET_SECONDS", 0.2)
    hung = [_Session(f"hung{number}", "stalls") for number in range(6)]
    started = time.monotonic()

    evidence = await _gather(chat(user("now"), called("a", 1)), toolsets=[*hung, tools("a")])

    assert time.monotonic() - started < 6 * 0.2
    assert [call.tool for call in evidence.calls] == ["a"]


async def test_each_toolset_is_opened_and_closed_inside_a_task_of_its_own() -> None:
    sessions = [_Session(name) for name in "xyz"]
    messages = chat(user("now"), *[called(name, 1) for name in "xyz"])

    await _gather(messages, toolsets=sessions)

    here = asyncio.current_task()
    [x, y, z] = [session.tasks for session in sessions]
    assert all(len(set(tasks)) == 1 and len(tasks) == 2 for tasks in (x, y, z))
    assert len({x[0], y[0], z[0], here}) == 4


async def test_where_two_toolsets_offer_a_tool_the_first_in_order_has_it_though_slower() -> None:
    first, second = _Session("first", "slow", tool="a"), _Session("second", tool="a")

    evidence = await _gather(chat(user("now"), called("a", 1)), toolsets=[first, second])

    assert [call.toolset for call in evidence.calls] == ["first"]


async def test_the_save_running_out_of_time_closes_every_toolset_being_listed() -> None:
    sessions = [_Session("one", "listing"), _Session("two", "listing")]
    messages = chat(user("now"), called("one", 1), called("two", 1))

    with pytest.raises(TimeoutError):
        async with asyncio.timeout(0.2):
            await _gather(messages, toolsets=sessions)

    assert [(session.opened, session.closed) for session in sessions] == [(1, 1), (1, 1)]


async def test_no_toolset_is_opened_where_no_call_waits_for_one() -> None:
    session = _Session("a")

    evidence = await _gather(
        chat(user("now"), called("pick", 1)), toolsets=[session], client_tools=["pick"]
    )

    assert (session.opened, [call.side for call in evidence.calls]) == (0, ["client"])


@pytest.mark.parametrize(
    ("asked", "rendered", "trusted"),
    [
        (ASKED, RENDERED, True),
        (RENDERED, RENDERED, True),
        (RENDERED - datetime.timedelta(hours=1), RENDERED, True),
        (RENDERED - datetime.timedelta(hours=1, seconds=1), RENDERED, False),
        (RENDERED + datetime.timedelta(seconds=1), RENDERED, False),
        (None, RENDERED, False),
        (ASKED.replace(tzinfo=None), RENDERED, False),
        (ASKED, RENDERED.replace(tzinfo=None), False),
    ],
)
async def test_the_render_has_a_time_only_where_its_request_vouches_for_it(
    asked: Any, rendered: Any, trusted: bool
) -> None:
    messages = chat(user("now"), rendered=rendered)
    messages[0].timestamp = asked

    assert (await _gather(messages)).rendered_at == (RENDERED if trusted else None)


async def test_a_render_with_no_request_before_it_has_no_time() -> None:
    assert (await _gather(chat())).rendered_at is None
    assert (await _gather(chat(user("now"), called("a", 1)[:1]))).rendered_at is None


async def test_a_response_stored_without_its_time_reads_as_now_and_is_not_trusted() -> None:
    stored = ModelMessagesTypeAdapter.dump_python(chat(user("now")), mode="json")
    del stored[1]["timestamp"]
    messages = ModelMessagesTypeAdapter.validate_python(stored)

    age = datetime.datetime.now(datetime.UTC) - messages[1].timestamp
    assert age < datetime.timedelta(hours=1)
    assert isinstance(messages[0], ModelRequest)
    assert (await _gather(messages)).rendered_at is None

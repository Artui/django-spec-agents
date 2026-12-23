from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from typing import Any

import pytest
from django.core.exceptions import PermissionDenied
from pydantic_ai import Agent
from pydantic_ai.toolsets import FunctionToolset, WrapperToolset

from django_spec_agents.widgets.types.replay_result import ReplayResult
from django_spec_agents.widgets.types.replay_status import ReplayStatus
from tests.widgets.test_unrun_context import _Books
from tests.widgets.test_unrun_toolset import _Wraps, innermost


@dataclass
class _Counted(WrapperToolset[Any]):
    """Notes each time it is entered and exited, and the error it was exited with."""

    name: str
    log: list[tuple[str, str, Any]]
    fails: str = ""
    per_run: bool = False

    async def for_run(self, ctx: Any) -> Any:
        return replace(self, name=f"{self.name} of the run") if self.per_run else self

    async def __aenter__(self) -> Any:
        if self.fails == "enter":
            raise RuntimeError(self.name)
        self.log.append((self.name, "enter", None))
        return self

    async def __aexit__(self, *error: Any) -> bool | None:
        self.log.append((self.name, "exit", error[0]))
        if self.fails == "exit":
            raise RuntimeError(self.name)
        return True if self.fails == "swallow" else None


@dataclass
class _Acts(WrapperToolset[Any]):
    """Does `act` to itself in the one step it is told to, before that step."""

    at: str
    act: Callable[[Any], None]

    def _at(self, step: str) -> None:
        if step == self.at:
            self.act(self)

    async def for_run(self, ctx: Any) -> Any:
        self._at("for_run")
        return await super().for_run(ctx)

    async def __aenter__(self) -> Any:
        self._at("enter")
        await super().__aenter__()
        self._at("entered")
        return self

    async def for_run_step(self, ctx: Any) -> Any:
        self._at("for_run_step")
        return await super().for_run_step(ctx)

    async def get_tools(self, ctx: Any) -> Any:
        self._at("get_tools")
        return await super().get_tools(ctx)

    async def call_tool(self, name: str, tool_args: Any, ctx: Any, tool: Any) -> Any:
        self._at("call_tool")
        return await super().call_tool(name, tool_args, ctx, tool)


@dataclass
class _Scene:
    """A host's toolset, an unrelated one, and a replay under a wrapper. Both share one log."""

    books: _Books = field(default_factory=_Books)
    log: list[tuple[str, str, Any]] = field(default_factory=list)

    def counted(self, name: str, **options: Any) -> _Counted:
        books = self.books if name == "host" else _Books()
        return _Counted(books.toolset("own"), name, self.log, **options)

    def wrapped_in(self, wrap: Callable[[Any], Any], **host: Any) -> _Books:
        toolsets = [self.counted("host", **host)]
        self.books.agent = Agent(toolsets=toolsets, capabilities=[_Wraps(wrap)])
        return self.books

    async def replay(self, wrap: Callable[[Any], Any], **host: Any) -> tuple[Any, str | None]:
        return await self.wrapped_in(wrap, **host).replay(toolset="own")


def _swap(how: str, other: Any) -> Callable[[Any], None]:
    """Puts `other` in place of the toolset the wrapper was given, or of the one inside it."""

    def act(wrapper: Any) -> None:
        if how == "given":
            wrapper.wrapped = other
        else:
            innermost(wrapper.wrapped).wrapped = other

    return act


HOST = [("host", "enter", None), ("host", "exit", None)]
OTHER = [("other", "enter", None), ("other", "exit", None)]
# A wrapper exits what it holds by then, entered or not, as on a run: that is its own doing.
BOTH = [("host", "enter", None), ("other", "exit", None), ("host", "exit", None)]


@pytest.mark.parametrize(
    ("step", "how", "log"),
    [
        ("for_run", "given", OTHER),
        ("for_run", "inside", []),
        ("enter", "given", OTHER),
        ("enter", "inside", []),
        ("for_run_step", "given", BOTH),
        ("for_run_step", "inside", HOST),
        ("get_tools", "given", BOTH),
        ("get_tools", "inside", HOST),
        ("call_tool", "given", BOTH),
        ("call_tool", "inside", HOST),
    ],
)
async def test_the_hosts_toolset_is_exited_as_often_as_entered_when_a_wrapper_swaps_it_out(
    step: str, how: str, log: list[Any]
) -> None:
    scene = _Scene()
    act = _swap(how, scene.counted("other"))

    result, _ = await scene.replay(lambda toolset: _Acts(toolset, step, act))

    assert (result.status, scene.log) == (ReplayStatus.REFUSED, log)


async def test_a_wrapper_that_swaps_nothing_exits_the_hosts_toolset_once() -> None:
    scene = _Scene()

    result, _ = await scene.replay(WrapperToolset)

    assert (result, scene.log) == (ReplayResult(ReplayStatus.OK, 41), HOST)


async def test_a_save_exits_the_hosts_toolset_when_a_wrapper_swaps_it_out() -> None:
    scene = _Scene()
    act = _swap("inside", scene.counted("other"))
    books = scene.wrapped_in(lambda toolset: _Acts(toolset, "get_tools", act))

    assert await books.compile("total") == []
    assert scene.log == [("host", "enter", None), ("host", "exit", PermissionDenied)]


@pytest.mark.parametrize("how", ["given", "inside"])
async def test_what_is_exited_is_the_instance_that_was_entered(how: str) -> None:
    scene = _Scene()
    act = _swap(how, FunctionToolset())

    await scene.replay(lambda toolset: _Acts(toolset, "get_tools", act), per_run=True)

    assert scene.log == [("host of the run", "enter", None), ("host of the run", "exit", None)]


@pytest.mark.parametrize("how", ["given", "inside"])
async def test_a_swapped_out_toolset_is_exited_with_the_error_that_ended_the_call(how: str) -> None:
    scene = _Scene()

    def act(wrapper: Any) -> None:
        _swap(how, FunctionToolset())(wrapper)
        raise asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        await scene.replay(lambda toolset: _Acts(toolset, "call_tool", act))

    assert scene.log == [("host", "enter", None), ("host", "exit", asyncio.CancelledError)]


@pytest.mark.parametrize("failing", ["host", "other"])
async def test_an_exit_that_fails_leaves_the_refusal_and_exits_the_hosts_toolset_once(
    failing: str, caplog: pytest.LogCaptureFixture
) -> None:
    scene = _Scene()
    act = _swap("given", scene.counted("other", fails="exit" if failing == "other" else ""))

    result, _ = await scene.replay(
        lambda toolset: _Acts(toolset, "call_tool", act),
        fails="exit" if failing == "host" else "",
    )

    assert (result.status, scene.log) == (ReplayStatus.REFUSED, BOTH)
    assert "Closing toolset 'own' after a replay failed" in caplog.text


async def test_a_toolset_that_fails_to_enter_is_not_exited() -> None:
    scene = _Scene()

    result, error = await scene.replay(WrapperToolset, fails="enter")

    assert (result.status, error, scene.log) == ("failed", "failed: RuntimeError: host", [])


async def test_a_wrapper_that_fails_once_the_hosts_toolset_is_entered_has_it_exited() -> None:
    scene = _Scene()

    def act(wrapper: Any) -> None:
        raise RuntimeError("wrapper")

    result, error = await scene.replay(lambda toolset: _Acts(toolset, "entered", act))

    assert (result.status, error) == ("failed", "failed: RuntimeError: wrapper")
    assert scene.log == [("host", "enter", None), ("host", "exit", RuntimeError)]


class _Twice(WrapperToolset[Any]):
    """Enters or exits what it wraps a second time."""

    again: str = ""

    async def __aenter__(self) -> Any:
        if self.again == "enter":
            await super().__aenter__()
        return await super().__aenter__()

    async def __aexit__(self, *error: Any) -> bool | None:
        if self.again == "exit":
            await super().__aexit__(*error)
        return await super().__aexit__(*error)


@pytest.mark.parametrize("fails", ["", "exit"])
@pytest.mark.parametrize("again", ["enter", "exit"])
async def test_a_wrapper_that_enters_or_exits_twice_leaves_the_count_even(
    again: str, fails: str
) -> None:
    scene = _Scene()

    def wrap(toolset: Any) -> Any:
        wrapper = _Twice(toolset)
        wrapper.again = again
        return wrapper

    result, _ = await scene.replay(wrap, fails=fails)

    entered, exited = HOST
    times = 2 if again == "enter" else 1
    assert (result.status, scene.log) == ("ok", [entered] * times + [exited] * times)


class _Silent(WrapperToolset[Any]):
    """Enters what it wraps twice and never exits it."""

    async def __aenter__(self) -> Any:
        await super().__aenter__()
        return await super().__aenter__()

    async def __aexit__(self, *error: Any) -> bool | None:
        return None


class _Swallows(WrapperToolset[Any]):
    """Exits what it wraps and answers that it handled the error."""

    async def __aexit__(self, *error: Any) -> bool | None:
        await super().__aexit__(*error)
        return True


def _raises(error: BaseException) -> Callable[[Any], None]:
    def act(wrapper: Any) -> None:
        raise error

    return act


@pytest.mark.parametrize("fails", ["", "exit"])
@pytest.mark.parametrize("error", [PermissionDenied("no"), asyncio.CancelledError()])
async def test_the_error_that_ended_the_opening_survives_a_close_that_fails(
    error: BaseException, fails: str, caplog: pytest.LogCaptureFixture
) -> None:
    scene = _Scene()
    act = _raises(error)

    def wrap(toolset: Any) -> Any:
        return _Acts(toolset, "entered", act)

    if isinstance(error, PermissionDenied):
        result, detail = await scene.replay(wrap, fails=fails)
        assert (result.status, detail) == (ReplayStatus.REFUSED, "refused: PermissionDenied: no")
    else:
        with pytest.raises(asyncio.CancelledError):
            await scene.replay(wrap, fails=fails)

    assert scene.log == [("host", "enter", None), ("host", "exit", type(error))]
    assert ("after it failed to open" in caplog.text) == (fails == "exit")


@pytest.mark.parametrize("how", ["", "given", "inside"])
async def test_a_cancelled_call_stays_cancelled_when_the_hosts_exit_fails(
    how: str, caplog: pytest.LogCaptureFixture
) -> None:
    scene = _Scene()

    def act(wrapper: Any) -> None:
        if how:
            _swap(how, FunctionToolset())(wrapper)
        raise asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        await scene.replay(lambda toolset: _Acts(toolset, "call_tool", act), fails="exit")

    assert scene.log == [("host", "enter", None), ("host", "exit", asyncio.CancelledError)]
    assert "after the call failed" in caplog.text


@pytest.mark.parametrize("swallows", ["host", "wrapper"])
async def test_an_exit_that_answers_true_does_not_suppress_a_cancelled_call(swallows: str) -> None:
    scene = _Scene()

    def act(wrapper: Any) -> None:
        raise asyncio.CancelledError

    def wrap(toolset: Any) -> Any:
        wrapped = _Acts(toolset, "call_tool", act)
        return _Swallows(wrapped) if swallows == "wrapper" else wrapped

    with pytest.raises(BaseException) as raised:  # noqa: B017, PT011
        await scene.replay(wrap, fails="swallow" if swallows == "host" else "")

    assert raised.type is asyncio.CancelledError


async def test_both_entries_of_a_toolset_a_wrapper_never_exits_are_exited_though_one_fails() -> (
    None
):
    scene = _Scene()

    result, _ = await scene.replay(_Silent, fails="exit")

    assert (result.status, scene.log) == ("ok", [*HOST[:1] * 2, *HOST[1:] * 2])


async def test_a_wrapper_that_exits_twice_over_a_toolset_that_closes_fine_logs_nothing(
    caplog: pytest.LogCaptureFixture,
) -> None:
    scene = _Scene()

    def wrap(toolset: Any) -> Any:
        wrapper = _Twice(toolset)
        wrapper.again = "exit"
        return wrapper

    result, _ = await scene.replay(wrap)

    assert (result.status, scene.log, caplog.text) == ("ok", HOST, "")


async def test_the_wrappers_are_told_what_the_hosts_exit_answered() -> None:
    scene = _Scene()
    answers: list[Any] = []

    class Asks(WrapperToolset[Any]):
        """Notes what exiting what it wraps answered."""

        async def __aexit__(self, *error: Any) -> bool | None:
            answers.append(await super().__aexit__(*error))
            return None

    await scene.replay(Asks, fails="swallow")

    assert answers == [True]

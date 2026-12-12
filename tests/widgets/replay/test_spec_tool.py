from __future__ import annotations

import datetime
from typing import Any

import pytest
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django_service_specs import (
    Parameter,
    Parameters,
    PermissionCheck,
    SelectorKind,
    SelectorSpec,
    ServiceError,
    ServiceSpec,
)

from django_spec_agents import AgentDeps
from django_spec_agents.spec_tools import SpecToolset
from django_spec_agents.widgets.recipe import (
    apply_path_outcomes,
    evaluate_recipe,
    parse_recipe,
    resolve_arguments,
)
from django_spec_agents.widgets.replay_tool_call import replay_tool_call
from django_spec_agents.widgets.types.replay_call import ReplayCall
from django_spec_agents.widgets.types.replay_mode import ReplayMode
from django_spec_agents.widgets.types.replay_result import ReplayResult
from django_spec_agents.widgets.types.replay_status import ReplayStatus
from tests.policy.audit.capturing_audit_logger import CapturingAuditLogger
from tests.spec_tools.kernel_specs import DenyAll, allow

CALLS: list[tuple[str, Any]] = []
_WORD = Parameters.of(Parameter("word", "string", required=True))


def _whose(*, user: Any, word: str) -> dict[str, Any]:
    CALLS.append(("whose", user))
    return {"username": user.username, "word": word}


def _rename(*, user: Any, word: str) -> dict[str, Any]:
    CALLS.append(("rename", user))
    return {"renamed": word}


def _denied_inside(*, user: Any) -> dict[str, Any]:
    raise PermissionDenied("row 7 belongs to saver")


def _broken() -> dict[str, Any]:
    raise ServiceError("the ledger at 10.0.0.7 is down")


class _OnlyTheSaver(PermissionCheck):
    """Lets one user read, and no one the widget is shared with."""

    def has_permission(self, principal: Any, spec: Any) -> bool:
        return principal.username == "saver"


def _read(selector: Any, reads: Parameters = _WORD, permissions: Any = None) -> SelectorSpec:
    return SelectorSpec(
        kind=SelectorKind.RETRIEVE,
        selector=selector,
        reads=reads,
        permissions=permissions or allow(),
    )


def _toolset() -> SpecToolset:
    return SpecToolset(
        {
            "whose": _read(_whose),
            "secret": _read(_whose, permissions=[DenyAll()]),
            "row_denied": _read(_denied_inside, Parameters.of()),
            "broken": _read(_broken, Parameters.of()),
            "rename": ServiceSpec(service=_rename, reads=_WORD, permissions=allow(), atomic=False),
        },
        id="specs",
        descriptions={n: n for n in ("whose", "secret", "row_denied", "broken", "rename")},
    )


@pytest.fixture(autouse=True)
def calls() -> None:
    CALLS.clear()


async def _replay(
    name: str, arguments: dict[str, Any] | None = None, **options: Any
) -> tuple[ReplayResult, CapturingAuditLogger, Any]:
    viewer = get_user_model()(username="viewer", pk=2)
    audit = CapturingAuditLogger()
    result = await replay_tool_call(
        [_toolset()],
        ReplayCall("specs", name, {"word": "hi"} if arguments is None else arguments),
        AgentDeps(user=viewer),
        **{"mode": ReplayMode.REFRESH, "audit_logger": audit, **options},
    )
    return result, audit, viewer


@pytest.mark.django_db(transaction=True)
async def test_a_read_replays_outside_a_run_as_the_viewer() -> None:
    result, audit, viewer = await _replay("whose")

    assert result == ReplayResult(ReplayStatus.OK, {"username": "viewer", "word": "hi"})
    assert [("whose", viewer)] == CALLS
    [event] = audit.events
    assert (event.tool_name, event.success, event.error) == ("whose", True, None)
    assert event.arguments_repr == '{"word": "hi"}'


@pytest.mark.django_db(transaction=True)
async def test_a_write_is_refused_on_refresh_and_never_called() -> None:
    result, audit, _ = await _replay("rename", consent=True)

    assert result == ReplayResult(ReplayStatus.REFUSED)
    assert CALLS == []
    [event] = audit.events
    assert (event.tool_name, event.success) == ("rename", False)


@pytest.mark.django_db(transaction=True)
async def test_a_write_runs_as_an_action_only_with_consent() -> None:
    refused, _, _ = await _replay("rename", mode=ReplayMode.ACTION)
    assert (refused.status, CALLS) == (ReplayStatus.REFUSED, [])

    agreed, _, viewer = await _replay("rename", mode=ReplayMode.ACTION, consent=True)

    assert agreed == ReplayResult(ReplayStatus.OK, {"renamed": "hi"})
    assert [("rename", viewer)] == CALLS


@pytest.mark.parametrize("name", ["secret", "row_denied"])
@pytest.mark.django_db(transaction=True)
async def test_a_denied_viewer_is_refused_and_told_nothing(name: str) -> None:
    arguments = {} if name == "row_denied" else None
    result, audit, _ = await _replay(name, arguments)

    assert result == ReplayResult(ReplayStatus.REFUSED)
    assert CALLS == []
    assert audit.events[0].success is False


@pytest.mark.django_db(transaction=True)
async def test_a_deactivated_viewer_is_refused() -> None:
    audit = CapturingAuditLogger()

    result = await replay_tool_call(
        [_toolset()],
        ReplayCall("specs", "whose", {"word": "hi"}),
        AgentDeps(user=get_user_model()(pk=2, username="viewer", is_active=False)),
        mode=ReplayMode.REFRESH,
        audit_logger=audit,
    )

    assert (result, CALLS) == (ReplayResult(ReplayStatus.REFUSED), [])
    assert (audit.events[0].error or "").startswith("refused: PrincipalUnavailable: ")


@pytest.mark.django_db(transaction=True)
async def test_a_failure_keeps_its_text_out_of_the_result() -> None:
    result, audit, _ = await _replay("broken", {})

    assert result == ReplayResult(ReplayStatus.FAILED)
    assert "10.0.0.7" not in repr(result)
    assert "10.0.0.7" in (audit.events[0].error or "")


@pytest.mark.django_db(transaction=True)
async def test_arguments_the_tool_no_longer_takes_fail_without_calling_it() -> None:
    result, _, _ = await _replay("whose", {"word": "hi", "gone": 1})

    assert (result.status, CALLS) == (ReplayStatus.FAILED, [])


@pytest.mark.django_db(transaction=True)
async def test_what_the_saver_saw_never_reaches_a_viewer_who_is_refused() -> None:
    toolset = SpecToolset(
        {"whose": _read(_whose, permissions=[_OnlyTheSaver()]), "open": _read(_whose)},
        id="specs",
        descriptions={"whose": "Whose.", "open": "Open."},
    )

    recipe = parse_recipe(
        {
            "format": "widget-recipe",
            "version": 1,
            "language": "jsonata-2/profile-1",
            "timezone": "UTC",
            "parameters": {"day": {"kind": "today"}},
            "calls": [
                {
                    "id": name,
                    "tool": name,
                    "toolset": "specs",
                    "side": "server",
                    "arguments": {"word": "2026-12-01"},
                    "argumentParameters": {"/word": "day"},
                }
                for name in ("whose", "open")
            ],
            "paths": {
                f"/{name}": {"calls": [name], "expr": f"calls.{name}.(username & ' ' & word)"}
                for name in ("whose", "open")
            },
            "frozen": ["/title"],
        }
    )
    at = datetime.datetime(2026, 12, 11, tzinfo=datetime.UTC)

    async def surface(username: str, saved: Any) -> Any:
        replayed = {
            call_id: await replay_tool_call(
                [toolset],
                ReplayCall("specs", call_id, arguments),
                AgentDeps(user=get_user_model()(pk=1, username=username)),
                mode=ReplayMode.REFRESH,
                audit_logger=CapturingAuditLogger(),
            )
            for call_id, arguments in resolve_arguments(recipe, at=at).items()
        }
        results = {
            call_id: result.value
            for call_id, result in replayed.items()
            if result.status == ReplayStatus.OK
        }
        return apply_path_outcomes(saved, evaluate_recipe(recipe, results, at=at))

    saved = await surface("saver", {"title": "Mine"})
    shown = await surface("viewer", saved)

    assert saved["whose"] == saved["open"] == "saver 2026-12-11"
    assert shown == {"title": "Mine", "open": "viewer 2026-12-11"}

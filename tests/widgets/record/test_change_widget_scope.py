from __future__ import annotations

import datetime
from collections.abc import Iterable
from dataclasses import replace
from typing import Any

import pytest
from asgiref.sync import async_to_sync, sync_to_async
from django.contrib.auth.models import AbstractBaseUser
from django.core.exceptions import ObjectDoesNotExist
from django.db import connection, models
from django.db.models import Q
from django.http import HttpRequest
from pydantic_ai import RunContext
from pydantic_ai.toolsets import AbstractToolset, FunctionToolset

from django_spec_agents import AgentDeps
from django_spec_agents.widgets import change_widget_scope as module
from django_spec_agents.widgets.actions.types.action_binding import ActionBinding
from django_spec_agents.widgets.change_widget_scope import change_widget_scope
from django_spec_agents.widgets.invalid_widget_error import InvalidWidgetError
from django_spec_agents.widgets.recipe import RecipeEvaluator
from django_spec_agents.widgets.replay_tool_call import replay_tool_call
from django_spec_agents.widgets.save_widget import save_widget
from django_spec_agents.widgets.types.replay_call import ReplayCall
from django_spec_agents.widgets.types.replay_mode import ReplayMode
from django_spec_agents.widgets.types.widget_draft import WidgetDraft
from django_spec_agents.widgets.types.widget_mode import WidgetMode
from django_spec_agents.widgets.types.widget_policy import WidgetPolicy
from django_spec_agents.widgets.types.widget_scope import WidgetScope
from django_spec_agents.widgets.widget_write_refused_error import WidgetWriteRefusedError
from tests.policy.audit.capturing_audit_logger import CapturingAuditLogger
from tests.widgets.actions.utils import PAY, Ledger, button, surface
from tests.widgets.compiler.utils import READ
from tests.widgets.record.testapp.models import TeamPolicy, TeamWidget, TeamWidgetPin
from tests.widgets.record.utils import live, recipe, request_as, snapshot

SHARED, PERSONAL = WidgetScope.SHARED, WidgetScope.PERSONAL
SAVED_AT = datetime.datetime(2026, 12, 1, 9, tzinfo=datetime.UTC)


def _change(
    policy: WidgetPolicy[TeamWidget],
    user: AbstractBaseUser,
    widget: TeamWidget,
    scope: Any,
    toolsets: Iterable[AbstractToolset[Any]] = (),
) -> TeamWidget:
    return async_to_sync(change_widget_scope)(
        policy,
        request_as(user),
        widget,
        scope,
        toolsets=toolsets,
        deps=AgentDeps(user=user),
    )


def _saved(policy: WidgetPolicy[TeamWidget], user: AbstractBaseUser, draft: Any) -> TeamWidget:
    widget = save_widget(policy, request_as(user), draft)
    TeamWidget.objects.filter(pk=widget.pk).update(saved_at=SAVED_AT)
    return TeamWidget.objects.get(pk=widget.pk)


def _invoices(binding: ActionBinding = PAY, scope: WidgetScope = PERSONAL) -> WidgetDraft:
    return WidgetDraft(
        title="Invoices",
        scope=scope,
        mode=WidgetMode.LIVE,
        operations=surface(button(), data={"total": 3}),
        recipe=recipe("/total"),
        actions={"mark_paid": binding},
    )


def _orders(counts: dict[int, int]) -> FunctionToolset[Any]:
    toolset: FunctionToolset[Any] = FunctionToolset(id="specs")

    def list_orders(ctx: RunContext[AgentDeps]) -> list[dict[str, int]]:
        return [{"id": n} for n in range(counts[ctx.deps.user.pk])]

    toolset.add_function(list_orders, metadata=READ)
    return toolset


def _refreshed(widget: TeamWidget, viewer: AbstractBaseUser, toolset: Any) -> dict[str, Any]:
    """What the viewer's refresh computes for each path of the widget."""
    held = widget.get_recipe()
    assert held is not None
    call = held.calls[0]
    replayed = async_to_sync(replay_tool_call)(
        [toolset],
        ReplayCall(call.toolset, call.tool),
        AgentDeps(user=viewer),
        mode=ReplayMode.REFRESH,
        audit_logger=CapturingAuditLogger(),
    )
    outcomes = RecipeEvaluator().evaluate(held, {call.id: replayed.value}, at=SAVED_AT)
    return {pointer: outcome.value for pointer, outcome in outcomes.items()}


class _BySaver(TeamPolicy):
    """Shows a personal widget to whoever saved it, as the admin's policy does."""

    def visible(self, request: HttpRequest) -> Iterable[TeamWidget]:
        mine = Q(scope=PERSONAL, saved_by=request.user)
        return TeamWidget.objects.filter(mine | Q(scope=SHARED))

    def can_write(self, request: HttpRequest, widget: TeamWidget) -> bool:
        return widget.saved_by_id == request.user.pk or request.user.is_staff


class _OneScope(TeamPolicy):
    """Writes the rows of one scope alone, so the stored row and the result can differ."""

    def __init__(self, scope: WidgetScope) -> None:
        self.scope = scope

    def can_write(self, request: HttpRequest, widget: TeamWidget) -> bool:
        return widget.scope == self.scope


class _KeepsNobody(TeamPolicy):
    def keeps_viewer(self, request: HttpRequest, widget: TeamWidget) -> bool:
        return widget.scope != PERSONAL


class _SharesSnapshots(TeamPolicy):
    def allows_shared_snapshot(self, request: HttpRequest, widget: TeamWidget) -> bool:
        return widget.scope == SHARED


class _Watches(TeamPolicy):
    """Records how deep in transactions each `can_write` was asked."""

    def __init__(self) -> None:
        self.depths: list[int] = []

    def can_write(self, request: HttpRequest, widget: TeamWidget) -> bool:
        self.depths.append(len(connection.savepoint_ids))
        return super().can_write(request, widget)


def test_sharing_keeps_the_widget_and_each_viewer_refreshes_their_own_data(
    member: AbstractBaseUser, other: AbstractBaseUser
) -> None:
    widget = _saved(TeamPolicy(), member, live("/total", "/note"))
    TeamWidgetPin.objects.create(widget=widget, user=member, position=3)
    assert list(TeamPolicy().visible(request_as(other))) == []

    shared = _change(TeamPolicy(), member, widget, SHARED)

    stored = TeamWidget.objects.get()
    assert (shared.pk, shared.scope) == (stored.pk, stored.scope) == (widget.pk, "shared")
    assert (stored.saved_by, stored.saved_at, stored.version) == (member, SAVED_AT, 1)
    assert list(TeamWidgetPin.objects.values_list("widget", "user", "position")) == [
        (widget.pk, member.pk, 3)
    ]
    assert widget.scope == PERSONAL
    assert list(TeamPolicy().visible(request_as(other))) == [stored]
    orders = _orders({member.pk: 4, other.pk: 2})
    assert _refreshed(stored, other, orders) == {"/total": 2, "/note": 2}
    assert _refreshed(stored, member, orders) == {"/total": 4, "/note": 4}


def test_a_frozen_path_is_refused_by_name_and_the_widget_stays_personal(
    member: AbstractBaseUser,
) -> None:
    widget = _saved(TeamPolicy(), member, live("/total", frozen=("/note",)))

    with pytest.raises(InvalidWidgetError, match='freeze "/note"') as raised:
        _change(TeamPolicy(), member, widget, SHARED)

    assert (raised.value.field, raised.value.code) == ("scope", "frozen_path")
    assert TeamWidget.objects.get().scope == PERSONAL


def test_a_frozen_path_is_refused_before_a_button_is_looked_up(member: AbstractBaseUser) -> None:
    toolset: FunctionToolset[Any] = FunctionToolset(id="tools")

    def set_status(invoice: int, status: str) -> str:
        raise AssertionError("a share calls no tool")

    toolset.add_function(set_status)
    draft = replace(_invoices(), recipe=recipe("/total", frozen=("/note",)))
    draft = replace(draft, operations=surface(button(), data={"total": 3, "note": "x"}))
    widget = _saved(TeamPolicy(), member, draft)

    with pytest.raises(InvalidWidgetError, match='freeze "/note"'):
        _change(TeamPolicy(), member, widget, SHARED, [toolset])


def test_a_button_whose_fixed_value_the_schema_does_not_list_is_refused_by_name(
    member: AbstractBaseUser,
) -> None:
    toolset: FunctionToolset[Any] = FunctionToolset(id="tools")

    def set_status(invoice: int, status: str) -> str:
        raise AssertionError("a share calls no tool")

    toolset.add_function(set_status)
    widget = _saved(TeamPolicy(), member, _invoices())

    with pytest.raises(InvalidWidgetError, match='"mark_paid".*does not list') as raised:
        _change(TeamPolicy(), member, widget, SHARED, [toolset])

    assert (raised.value.field, raised.value.code) == ("scope", "unavailable_button")
    assert "from the chat" in str(raised.value)
    assert TeamWidget.objects.get().scope == PERSONAL


def test_a_button_whose_tool_the_sharer_cannot_reach_is_refused_by_name(
    member: AbstractBaseUser,
) -> None:
    widget = _saved(TeamPolicy(), member, _invoices())

    for toolsets in ([], [Ledger().toolset.filtered(lambda ctx, tool: False)]):
        with pytest.raises(InvalidWidgetError, match='"mark_paid".*cannot be reached') as raised:
            _change(TeamPolicy(), member, widget, SHARED, toolsets)
        assert raised.value.code == "unavailable_button"

    assert TeamWidget.objects.get().scope == PERSONAL


def test_a_button_whose_fixed_value_the_schema_lists_is_shared(member: AbstractBaseUser) -> None:
    ledger = Ledger()
    widget = _saved(TeamPolicy(), member, _invoices())

    shared = _change(TeamPolicy(), member, widget, SHARED, [ledger.toolset])

    assert shared.scope == TeamWidget.objects.get().scope == SHARED
    assert ledger.calls == []


@pytest.mark.parametrize("writes", [SHARED, PERSONAL], ids=["stored-row", "result"])
def test_a_caller_the_policy_refuses_for_the_stored_row_or_the_result_is_refused(
    writes: WidgetScope, member: AbstractBaseUser
) -> None:
    widget = _saved(TeamPolicy(), member, live("/total", frozen=("/note",)))

    with pytest.raises(WidgetWriteRefusedError):
        _change(_OneScope(writes), member, widget, SHARED)

    assert TeamWidget.objects.get().scope == PERSONAL


def test_a_shared_snapshot_needs_the_policys_word(member: AbstractBaseUser) -> None:
    widget = _saved(TeamPolicy(), member, snapshot())

    with pytest.raises(WidgetWriteRefusedError, match="snapshot"):
        _change(TeamPolicy(), member, widget, SHARED)
    assert TeamWidget.objects.get().scope == PERSONAL

    shared = _change(_SharesSnapshots(), member, widget, SHARED)
    assert (shared.scope, shared.version, shared.saved_at) == (SHARED, 1, SAVED_AT)


@pytest.mark.parametrize(
    ("policy", "sees"),
    [(TeamPolicy(), "member"), (_BySaver(), "admin")],
    ids=["by-owner", "by-saver"],
)
def test_taking_it_back_hides_it_from_all_but_whom_the_policy_shows(
    policy: WidgetPolicy[TeamWidget],
    sees: str,
    member: AbstractBaseUser,
    other: AbstractBaseUser,
    admin: AbstractBaseUser,
) -> None:
    widget = _saved(TeamPolicy(), admin, live("/total", "/note", scope=SHARED))
    TeamWidget.objects.update(owner=member)
    for viewer in (member, other, admin):
        TeamWidgetPin.objects.create(widget=widget, user=viewer)

    taken = _change(policy, admin, widget, PERSONAL)

    assert (taken.scope, taken.version, taken.saved_by) == (PERSONAL, 1, admin)
    users = {"member": member, "other": other, "admin": admin}
    seen = {name for name, user in users.items() if list(policy.visible(request_as(user)))}
    assert seen == {sees}
    _change(policy, users[sees], taken, SHARED)
    assert list(policy.visible(request_as(other))) == [TeamWidget.objects.get()]
    assert TeamWidgetPin.objects.count() == 3


def test_taking_it_back_asks_can_write_of_the_shared_row_alone(admin: AbstractBaseUser) -> None:
    widget = _saved(TeamPolicy(), admin, live("/total", "/note", scope=SHARED))

    taken = _change(_OneScope(SHARED), admin, widget, PERSONAL)

    assert taken.scope == PERSONAL
    with pytest.raises(WidgetWriteRefusedError):
        _change(_OneScope(PERSONAL), admin, _change(TeamPolicy(), admin, taken, SHARED), PERSONAL)


def test_a_policy_that_would_keep_no_viewer_refuses_taking_it_back(
    member: AbstractBaseUser,
) -> None:
    widget = _saved(TeamPolicy(), member, live("/total", "/note", scope=SHARED))

    with pytest.raises(InvalidWidgetError, match="delete it instead") as raised:
        _change(_KeepsNobody(), member, widget, PERSONAL)

    assert (raised.value.field, raised.value.code) == ("scope", "no_viewer")
    assert TeamWidget.objects.get().scope == SHARED


def test_a_policy_without_keeps_viewer_allows_taking_it_back(member: AbstractBaseUser) -> None:
    widget = _saved(TeamPolicy(), member, live("/total", "/note", scope=SHARED))

    assert "keeps_viewer" not in vars(TeamPolicy)
    assert _change(TeamPolicy(), member, widget, PERSONAL).scope == PERSONAL


def test_the_same_request_twice_changes_nothing_the_second_time(
    member: AbstractBaseUser, other: AbstractBaseUser
) -> None:
    widget = _saved(TeamPolicy(), member, _invoices())
    toolsets = [Ledger().toolset]

    first = _change(TeamPolicy(), member, widget, SHARED, toolsets)
    second = _change(TeamPolicy(), member, widget, SHARED, [])

    assert (first.pk, first.scope, first.version) == (second.pk, second.scope, second.version)
    assert TeamWidget.objects.get().saved_at == SAVED_AT
    with pytest.raises(WidgetWriteRefusedError):
        _change(TeamPolicy(), other, widget, PERSONAL)


def test_an_unknown_scope_is_refused(member: AbstractBaseUser) -> None:
    widget = _saved(TeamPolicy(), member, live("/total", "/note"))

    with pytest.raises(InvalidWidgetError, match="personal or shared") as raised:
        _change(TeamPolicy(), member, widget, "public")

    assert (raised.value.field, raised.value.code) == ("scope", None)


def test_a_widget_whose_row_is_gone_is_not_found(member: AbstractBaseUser) -> None:
    widget = _saved(TeamPolicy(), member, live("/total", "/note"))
    TeamWidget.objects.all().delete()

    with pytest.raises(TeamWidget.DoesNotExist):
        _change(TeamPolicy(), member, widget, SHARED)


def test_the_row_is_locked_and_judged_and_written_in_one_transaction(
    member: AbstractBaseUser, monkeypatch: pytest.MonkeyPatch
) -> None:
    widget = _saved(TeamPolicy(), member, live("/total", "/note"))
    locked: list[bool] = []
    select = models.QuerySet.select_for_update

    def watch(self: models.QuerySet, *args: Any, **kwargs: Any) -> models.QuerySet:
        locked.append(True)
        return select(self, *args, **kwargs)

    monkeypatch.setattr(models.QuerySet, "select_for_update", watch)
    policy = _Watches()
    _change(policy, member, widget, SHARED)

    assert locked == [True]
    assert policy.depths == [0, 0, 1, 1]


def test_two_at_once_leave_the_last_scope_on_one_row(member: AbstractBaseUser) -> None:
    widget = _saved(TeamPolicy(), member, live("/total", "/note"))
    stale = TeamWidget.objects.get()

    _change(TeamPolicy(), member, widget, SHARED)
    _change(TeamPolicy(), member, stale, PERSONAL)

    stored = TeamWidget.objects.get()
    assert (stored.scope, stored.version, stored.saved_at) == (PERSONAL, 1, SAVED_AT)


def _meanwhile(monkeypatch: pytest.MonkeyPatch, step: Any) -> None:
    """Runs `step` once while the buttons are checked, before the row is locked."""
    check = module._replay
    steps = [step]

    async def replay(*args: Any) -> Any:
        if steps:
            await sync_to_async(steps.pop(), thread_sensitive=True)()
        return await check(*args)

    monkeypatch.setattr(module, "_replay", replay)


def test_a_share_that_lands_while_the_buttons_are_checked_answers_the_same(
    member: AbstractBaseUser, monkeypatch: pytest.MonkeyPatch
) -> None:
    widget = _saved(TeamPolicy(), member, _invoices())
    toolsets = [Ledger().toolset]
    _meanwhile(monkeypatch, lambda: _change(TeamPolicy(), member, widget, SHARED, toolsets))

    shared = _change(TeamPolicy(), member, widget, SHARED, toolsets)

    assert (shared.scope, shared.version) == (SHARED, 1)


def test_buttons_saved_anew_while_checked_are_checked_again(
    member: AbstractBaseUser, monkeypatch: pytest.MonkeyPatch
) -> None:
    widget = _saved(TeamPolicy(), member, _invoices())
    unlisted = replace(PAY, fixed={"status": "paid", "note": "by hand"})
    _meanwhile(
        monkeypatch,
        lambda: save_widget(TeamPolicy(), request_as(member), _invoices(unlisted), widget),
    )

    with pytest.raises(InvalidWidgetError, match='"mark_paid".*does not list'):
        _change(TeamPolicy(), member, widget, SHARED, [Ledger().toolset])

    assert TeamWidget.objects.get().scope == PERSONAL


def test_a_delete_that_lands_while_the_buttons_are_checked_is_not_found(
    member: AbstractBaseUser, monkeypatch: pytest.MonkeyPatch
) -> None:
    widget = _saved(TeamPolicy(), member, _invoices())
    _meanwhile(monkeypatch, lambda: TeamWidget.objects.all().delete())

    with pytest.raises(ObjectDoesNotExist):
        _change(TeamPolicy(), member, widget, SHARED, [Ledger().toolset])

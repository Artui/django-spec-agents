from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest
from django.contrib.auth.models import AbstractBaseUser

from django_spec_agents.widgets.actions.types.action_binding import ActionBinding
from django_spec_agents.widgets.actions.utils import dump_binding
from django_spec_agents.widgets.invalid_widget_error import InvalidWidgetError
from django_spec_agents.widgets.save_widget import save_widget
from django_spec_agents.widgets.types.widget_draft import WidgetDraft
from django_spec_agents.widgets.types.widget_mode import WidgetMode
from django_spec_agents.widgets.types.widget_scope import WidgetScope
from tests.widgets.actions.utils import PAY, button, surface
from tests.widgets.record.testapp.models import TeamPolicy, TeamWidget
from tests.widgets.record.utils import recipe, request_as, snapshot

BOUND = {"mark_paid": PAY}


def _draft(actions: Any, *buttons: dict[str, Any], **fields: Any) -> WidgetDraft:
    return WidgetDraft(
        **{
            "title": "Invoices",
            "scope": WidgetScope.PERSONAL,
            "mode": WidgetMode.LIVE,
            "operations": surface(*(buttons or [button()])),
            "recipe": recipe(frozen=("",)),
            "actions": actions,
            **fields,
        }
    )


def test_a_widget_keeps_its_actions_beside_a_recipe_that_binds_nothing(
    member: AbstractBaseUser,
) -> None:
    save_widget(TeamPolicy(), request_as(member), _draft(BOUND))

    assert TeamWidget.objects.get().actions == {"mark_paid": dump_binding(PAY)}


def test_saving_again_replaces_the_actions_and_raises_the_version(
    member: AbstractBaseUser,
) -> None:
    request = request_as(member)
    saved = save_widget(TeamPolicy(), request, _draft(BOUND))

    again = save_widget(TeamPolicy(), request, _draft({}), saved)

    assert (again.actions, again.version) == ({}, saved.version + 1)


def test_a_snapshot_takes_no_actions(member: AbstractBaseUser) -> None:
    with pytest.raises(InvalidWidgetError, match="takes no actions") as refused:
        save_widget(TeamPolicy(), request_as(member), replace(snapshot(), actions=BOUND))

    assert refused.value.field == "actions"


@pytest.mark.parametrize(
    ("actions", "buttons", "says"),
    [
        ({"archive": PAY}, [button()], 'No component sends the action "archive"'),
        (BOUND, [button(context={"id": 7})], 'without "invoice"'),
        (BOUND, [button(), button(context=None)], 'without "invoice"'),
    ],
)
def test_an_action_its_surface_does_not_send_is_refused(
    member: AbstractBaseUser,
    actions: dict[str, ActionBinding],
    buttons: list[dict[str, Any]],
    says: str,
) -> None:
    with pytest.raises(InvalidWidgetError, match=says) as refused:
        save_widget(TeamPolicy(), request_as(member), _draft(actions, *buttons))

    assert refused.value.field == "actions"


@pytest.mark.parametrize("stored", [[], None, {"mark_paid": {"tool": "Blue Harbour"}}])
def test_a_plain_save_of_unreadable_actions_is_refused(
    member: AbstractBaseUser, stored: Any
) -> None:
    saved = save_widget(TeamPolicy(), request_as(member), _draft(BOUND))
    saved.actions = stored

    with pytest.raises(InvalidWidgetError) as refused:
        saved.save(update_fields=["actions"])

    assert refused.value.field == "actions"
    assert "Blue Harbour" not in str(refused.value)
    saved.title = "Renamed"
    saved.save(update_fields=["title"])


@pytest.mark.parametrize("components", [5, True, None])
def test_a_surface_with_odd_components_is_still_saved(
    member: AbstractBaseUser, components: Any
) -> None:
    operations = surface(button())
    operations[1]["updateComponents"]["components"] = components

    saved = save_widget(TeamPolicy(), request_as(member), _draft({}, operations=operations))

    assert saved.operations == operations

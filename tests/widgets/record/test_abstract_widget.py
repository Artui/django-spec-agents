from __future__ import annotations

from typing import Any

import pytest
from django.contrib.auth.models import AbstractBaseUser
from django.db import models

from django_spec_agents.widgets.invalid_widget_error import InvalidWidgetError
from django_spec_agents.widgets.recipe import RecipeError, dump_recipe
from tests.widgets.record.testapp.models import TeamWidget
from tests.widgets.record.utils import CATALOG, DATA, drawn, recipe

SURFACE = {"surfaceId": "orders"}
OTHER = {"version": "1.0", "updateComponents": {"surfaceId": "other", "components": []}}


def _widget(owner: AbstractBaseUser, **changes: Any) -> TeamWidget:
    """A personal live widget with `/total` bound and `/note` frozen, unsaved."""
    stored = dump_recipe(recipe("/total", frozen=("/note",)))
    content = {"scope": "personal", "mode": "live", "operations": drawn(), "recipe": stored}
    return TeamWidget(
        **{"owner": owner, "title": "Orders", "catalog_id": CATALOG} | content | changes
    )


def test_a_personal_live_widget_keeps_a_frozen_path(member: AbstractBaseUser) -> None:
    _widget(member).save()
    stored = TeamWidget.objects.get()

    assert stored.get_recipe() == recipe("/total", frozen=("/note",))
    assert stored.operations == drawn()
    assert (stored.version, stored.catalog_id) == (1, CATALOG)


SHARED = {"scope": "shared"}
SNAPSHOT = {"mode": "snapshot", "recipe": None}


@pytest.mark.parametrize(
    ("changes", "field", "said"),
    [
        ({"scope": "tenant"}, "scope", "personal or shared"),
        ({"mode": ""}, "mode", "live or snapshot"),
        ({"recipe": None}, "recipe", "needs a recipe"),
        ({"mode": "snapshot"}, "recipe", "has no recipe"),
        ({"recipe": {"format": "widget-recipe", "version": 2}}, "recipe", "is unsupported"),
        ({"recipe": dump_recipe(recipe("/total")) | {"calls": []}}, "recipe", "is invalid"),
        ({"recipe": dump_recipe(recipe("/total"))}, "recipe", 'nor freezes "/note"'),
        ({"operations": drawn({**DATA, "extra": []})}, "recipe", 'nor freezes "/extra"'),
        (
            {"operations": drawn({**DATA, **{f"k{n}": n for n in range(7)}})},
            "recipe",
            'nor freezes "/k0", "/k1", "/k2", "/k3", "/k4" and 2 more',
        ),
        (SHARED, "scope", 'cannot freeze "/note"'),
        (SHARED | {"recipe": dump_recipe(recipe(frozen=("",)))}, "scope", 'cannot freeze ""'),
        ({"operations": drawn(DATA, drawn()[2])}, "operations", "once"),
        (SNAPSHOT | {"operations": {}}, "operations", "not A2UI messages"),
        (SNAPSHOT | {"operations": [*drawn(), "text"]}, "operations", "not A2UI messages"),
        (
            SNAPSHOT | {"operations": [*drawn(), {"deleteSurface": SURFACE}]},
            "operations",
            "not A2UI messages",
        ),
        (
            {"operations": [{**drawn()[0], "dataModelUpdate": {"total": 3}}, *drawn()[1:]]},
            "operations",
            "not A2UI messages",
        ),
        (SNAPSHOT | {"operations": [{"createSurface": []}]}, "operations", "not A2UI messages"),
        (SNAPSHOT | {"operations": [{"version": "1.0"}]}, "operations", "not A2UI messages"),
        (SNAPSHOT | {"operations": [drawn()[0] | drawn()[1]]}, "operations", "not A2UI messages"),
        (SNAPSHOT | {"operations": drawn()[1:]}, "operations", "one surface"),
        (SNAPSHOT | {"operations": drawn(DATA, drawn()[0])}, "operations", "one surface"),
        (SNAPSHOT | {"operations": drawn(DATA, OTHER)}, "operations", "one surface"),
        (SNAPSHOT | {"catalog_id": "another"}, "catalog_id", "another catalog"),
        (
            SNAPSHOT | {"catalog_id": "", "operations": [{"createSurface": {"catalogId": ""}}]},
            "catalog_id",
            "another catalog",
        ),
    ],
)
def test_content_that_breaks_a_rule_is_refused_by_a_plain_save(
    member: AbstractBaseUser, changes: dict[str, Any], field: str, said: str
) -> None:
    with pytest.raises(InvalidWidgetError) as refused:
        _widget(member, **changes).save()

    assert refused.value.field == field
    assert said in str(refused.value)
    assert not TeamWidget.objects.exists()


def test_no_refusal_quotes_what_the_widget_holds(member: AbstractBaseUser) -> None:
    broken = dump_recipe(recipe("/total")) | {"timezone": "secret place"}

    with pytest.raises(InvalidWidgetError) as refused:
        _widget(member, recipe=broken).save()

    assert "secret" not in str(refused.value)
    assert "secret" in str(refused.value.__cause__)


def test_a_snapshot_keeps_any_number_of_data_writes(member: AbstractBaseUser) -> None:
    below = {"updateDataModel": {**SURFACE, "path": "/total", "value": 4}}
    _widget(member, **SNAPSHOT, operations=drawn(DATA, below)).save()

    assert TeamWidget.objects.get().get_recipe() is None


def test_a_saved_widgets_mode_is_fixed(member: AbstractBaseUser) -> None:
    widget = _widget(member)
    widget.save()
    widget.mode, widget.recipe = "snapshot", None

    with pytest.raises(InvalidWidgetError, match="mode cannot change"):
        widget.save()

    assert TeamWidget.objects.get().mode == "live"


def test_a_widget_whose_recipe_is_no_longer_read_can_still_be_renamed(
    member: AbstractBaseUser,
) -> None:
    widget = _widget(member)
    widget.save()
    TeamWidget.objects.update(recipe={"format": "widget-recipe", "version": 0})
    widget.refresh_from_db()
    widget.title = "Renamed"
    widget.save(update_fields=["title"])

    assert TeamWidget.objects.get().title == "Renamed"
    with pytest.raises(RecipeError) as unread:
        widget.get_recipe()
    assert unread.value.code == "unsupported"
    with pytest.raises(InvalidWidgetError):
        widget.save(update_fields=["scope"])


def test_sharing_by_a_plain_save_is_checked(member: AbstractBaseUser) -> None:
    widget = _widget(member)
    widget.save()
    widget.scope = "shared"

    with pytest.raises(InvalidWidgetError, match="cannot freeze"):
        widget.save(update_fields=["scope"])


class _Replica:
    """Reads from a database that is not there, as a replica that lags would mislead."""

    def db_for_read(self, model: type[models.Model], **hints: Any) -> str:
        return "replica"

    def db_for_write(self, model: type[models.Model], **hints: Any) -> str:
        return "default"


def test_the_stored_mode_is_read_where_the_widget_was(
    member: AbstractBaseUser, settings: Any
) -> None:
    widget = _widget(member)
    widget.save()
    settings.DATABASE_ROUTERS = [_Replica()]
    widget.mode, widget.recipe = "snapshot", None

    with pytest.raises(InvalidWidgetError, match="mode cannot change"):
        widget.save()


class _HidesAll(models.Manager):
    def get_queryset(self) -> models.QuerySet:
        return super().get_queryset().none()


def test_the_stored_mode_is_read_past_a_manager_that_hides_rows(
    member: AbstractBaseUser, monkeypatch: pytest.MonkeyPatch
) -> None:
    widget = _widget(member)
    widget.save()
    hides = _HidesAll()
    hides.model = TeamWidget
    monkeypatch.setattr(TeamWidget._meta, "default_manager", hides)
    widget.mode, widget.recipe = "snapshot", None

    with pytest.raises(InvalidWidgetError, match="mode cannot change"):
        widget.save()

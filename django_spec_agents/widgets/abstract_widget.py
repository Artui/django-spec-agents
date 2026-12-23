from __future__ import annotations

import copy
from collections.abc import Sequence
from typing import Any, Self

from django.conf import settings
from django.db import models
from django.utils import timezone

from django_spec_agents.widgets.actions.surface_actions import surface_actions
from django_spec_agents.widgets.actions.utils import parse_binding, unsent_keys
from django_spec_agents.widgets.invalid_widget_error import InvalidWidgetError
from django_spec_agents.widgets.recipe.parse_recipe import parse_recipe
from django_spec_agents.widgets.recipe.types.recipe import Recipe
from django_spec_agents.widgets.recipe.types.recipe_error import RecipeError
from django_spec_agents.widgets.recipe.types.recipe_path import RecipePath
from django_spec_agents.widgets.types.widget_mode import WidgetMode
from django_spec_agents.widgets.types.widget_policy import WidgetPolicy
from django_spec_agents.widgets.types.widget_scope import WidgetScope
from django_spec_agents.widgets.uncovered_pointers import uncovered_pointers
from django_spec_agents.widgets.utils import write_database
from django_spec_agents.widgets.widget_data import widget_data

_CHECKED = frozenset({"scope", "mode", "operations", "catalog_id", "recipe", "actions"})
_KINDS = frozenset({"createSurface", "updateComponents", "updateDataModel"})


class AbstractWidget(models.Model):
    """A surface an agent drew, saved; the consumer subclasses it with its owner and policy.

    `saved_by` and `saved_at` say whose data it holds and from when, and each save of new
    content through `save_widget` raises `version`. Nothing here evaluates a recipe.
    """

    title = models.TextField()
    scope = models.CharField(max_length=16)
    mode = models.CharField(max_length=16)
    operations = models.JSONField()
    catalog_id = models.TextField()
    recipe = models.JSONField(null=True, blank=True, default=None)
    actions = models.JSONField(blank=True, default=dict)
    version = models.PositiveIntegerField(default=1)
    saved_by = models.ForeignKey(  # ty: ignore[deprecated]
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    saved_at = models.DateTimeField(default=timezone.now)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        abstract = True

    @classmethod
    def widget_policy(cls) -> WidgetPolicy[Self] | None:
        """The policy every read and write goes through; `None` fails the system check."""
        return None

    def get_recipe(self) -> Recipe | None:
        """The recipe, `None` for a snapshot. Raises `RecipeError` for one to compile again."""
        return None if self.recipe is None else parse_recipe(self.recipe)

    def save(self, *args: Any, **kwargs: Any) -> None:
        """Save, raising `InvalidWidgetError` for content that breaks its mode's or scope's rules.

        A save whose `update_fields` names some of that content checks what the row will hold,
        the rest read from the stored row on the database being written. One that names none is
        not checked, so a widget whose recipe this release no longer reads can still be renamed.
        """
        update_fields = kwargs.get("update_fields")
        named = _CHECKED if update_fields is None else _CHECKED.intersection(update_fields)
        if named:
            self._check_content(named, kwargs.get("using"))
        super().save(*args, **kwargs)

    def _check_content(self, named: frozenset[str], using: str | None) -> None:
        stored = self._stored(named, using)
        held = copy.copy(self)
        for field, value in (stored or {}).items():
            if field not in named:
                setattr(held, field, value)
        held._check(None if stored is None else stored["mode"])

    def _stored(self, named: frozenset[str], using: str | None) -> dict[str, Any] | None:
        """The stored row's mode and every checked field `named` leaves out, in one read."""
        if self._state.adding:
            return None
        rows = type(self)._base_manager.using(using or write_database(self)).filter(pk=self.pk)
        return rows.values("mode", *(_CHECKED - named)).first()

    def _check(self, stored_mode: str | None) -> None:
        if self.scope not in list(WidgetScope):
            raise InvalidWidgetError("The scope is personal or shared.", field="scope")
        if self.mode not in list(WidgetMode):
            raise InvalidWidgetError("The mode is live or snapshot.", field="mode")
        if stored_mode not in (None, self.mode):
            raise InvalidWidgetError("A saved widget's mode cannot change.", field="mode")
        _check_surface(self.operations, self.catalog_id)
        if self.mode == WidgetMode.LIVE:
            self._check_live()
        elif self.recipe is not None:
            raise InvalidWidgetError("A snapshot has no recipe.", field="recipe")
        elif self.actions:
            raise InvalidWidgetError("A snapshot takes no actions.", field="actions")

    def _check_live(self) -> None:
        """A value under no pointer would reach every viewer as the saver saw it."""
        try:
            recipe = self.get_recipe()
        except RecipeError as error:
            raise InvalidWidgetError(f"The recipe is {error.code}.", field="recipe") from error
        if recipe is None:
            raise InvalidWidgetError("A live widget needs a recipe.", field="recipe")
        if blind := [at for at, path in recipe.paths.items() if _reads_no_call(path)]:
            raise InvalidWidgetError(
                f"The recipe path {_named(blind)} reads no call, so freeze it instead.",
                field="recipe",
            )
        pointers = [*recipe.paths, *recipe.frozen]
        if uncovered := uncovered_pointers(widget_data(self.operations), pointers):
            raise InvalidWidgetError(
                f"The recipe neither binds nor freezes {_named(uncovered)}.", field="recipe"
            )
        if self.scope == WidgetScope.SHARED and recipe.frozen:
            raise InvalidWidgetError(
                f"A shared live widget cannot freeze {_named(recipe.frozen)}.",
                field="scope",
                code="frozen_path",
            )
        _check_actions(self.actions, self.operations)


def _check_actions(actions: Any, operations: Any) -> None:
    """Each binding reads, and takes from the click only what every sender of its name sends."""
    if not isinstance(actions, dict):
        raise InvalidWidgetError("The actions are not bindings by name.", field="actions")
    sent = surface_actions(operations)
    for name, document in actions.items():
        try:
            binding = parse_binding(document)
        except ValueError as error:
            raise InvalidWidgetError(
                f'The action "{name}" is not a binding.', field="actions"
            ) from error
        if name not in sent:
            raise InvalidWidgetError(f'No component sends the action "{name}".', field="actions")
        if unsent := unsent_keys(binding, sent[name]):
            raise InvalidWidgetError(
                f'A component sends the action "{name}" without {_named(unsent)}.', field="actions"
            )


def _check_surface(operations: Any, catalog_id: str) -> None:
    """One surface under `catalog_id`, drawn by the kinds whose data `widget_data` can find."""
    if not isinstance(operations, list) or not all(map(_is_known, operations)):
        raise InvalidWidgetError(
            "The operations are not A2UI messages that draw a surface.", field="operations"
        )
    bodies = [body for op in operations for kind, body in op.items() if kind != "version"]
    created = [op["createSurface"] for op in operations if "createSurface" in op]
    if len(created) != 1 or len({str(body.get("surfaceId")) for body in bodies}) != 1:
        raise InvalidWidgetError("A widget is one surface.", field="operations")
    if not catalog_id or created[0].get("catalogId") != catalog_id:
        raise InvalidWidgetError("The surface names another catalog.", field="catalog_id")


def _reads_no_call(path: RecipePath) -> bool:
    """A path that names no call or whose expression never reads `calls` holds a constant."""
    return not path.calls or "calls" not in path.expr


def _is_known(operation: Any) -> bool:
    if not isinstance(operation, dict):
        return False
    kinds = operation.keys() - {"version"}
    return len(kinds) == 1 and kinds <= _KINDS and isinstance(operation[min(kinds)], dict)


def _named(pointers: Sequence[str]) -> str:
    """The first few, quoted: `""` is the whole of the data."""
    named = ", ".join(f'"{pointer}"' for pointer in pointers[:5])
    return f"{named} and {len(pointers) - 5} more" if len(pointers) > 5 else named


__all__ = ["AbstractWidget"]

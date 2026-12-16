from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from django.contrib.auth import get_user_model
from django.db.models import QuerySet
from django.shortcuts import get_object_or_404
from django_service_specs import (
    ContextArguments,
    Output,
    OutputField,
    Parameter,
    Parameters,
    Presenter,
    SelectorKind,
    SelectorSpec,
    Unrestricted,
)

from django_spec_agents.spec_tools import SpecToolset


class MemberPresenter(Presenter):
    def output(self) -> Output:
        return Output([OutputField("username", "string")])

    def present(self, value: Any) -> Any:
        return {"username": value.username}


# --8<-- [start:spec]
def scope(*, view: Any) -> dict[str, Any]:
    return {"group_pk": view.kwargs["group"]}


def members(*, group_pk: int) -> QuerySet[Any]:
    """List a group's members."""
    return get_user_model().objects.filter(groups=group_pk).order_by("pk")


MEMBERS = SelectorSpec(
    kind=SelectorKind.LIST,
    selector=members,
    kwargs=scope,
    presenter=MemberPresenter(),
    permissions=[Unrestricted()],
)
# --8<-- [end:spec]


# --8<-- [start:toolset]
def group_view(*, user: Any, arguments: Any) -> dict[str, Any]:
    group = get_object_or_404(user.groups, pk=arguments["group"])
    return {"view": SimpleNamespace(kwargs={"group": group.pk})}


MEMBERS_OF_A_GROUP = MEMBERS.derive(
    context_arguments=ContextArguments(
        parameters=Parameters.of(Parameter("group", "integer", required=True)),
        build=group_view,
    )
)

toolset = SpecToolset({"members": MEMBERS_OF_A_GROUP}, docstring_descriptions=True)
# --8<-- [end:toolset]

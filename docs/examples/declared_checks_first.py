from __future__ import annotations

# --8<-- [start:recipe]
import inspect
from dataclasses import replace
from typing import Any

from django import forms
from django.contrib.auth import get_user_model
from django_service_specs import (
    FormValidator,
    Parameter,
    Parameters,
    PermissionCheck,
    PermissionCheckDenied,
    SelectorKind,
    SelectorSpec,
    ServiceError,
    ServiceSpec,
    kernel_spec,
)
from pydantic_ai import RunContext, ToolFailed
from pydantic_ai.toolsets import ToolsetTool

from django_spec_agents.spec_tools import SpecToolset


class MayChangeEmail(PermissionCheck):
    def has_permission(self, principal: Any, spec: Any) -> bool:
        return principal.is_staff

    def has_object_permission(self, principal: Any, spec: Any, target: Any) -> bool:
        return principal.is_superuser or not target.is_superuser


class EmailForm(forms.Form):
    email = forms.EmailField()


def find_account(*, username: str) -> Any:
    return get_user_model().objects.get(username=username)


def still_open(*, instance: Any) -> None:
    if not instance.is_active:
        raise ServiceError("This account is closed.")


def change_email(*, instance: Any, data: dict[str, Any]) -> dict[str, str]:
    """Change the email address of an account."""
    instance.email = data["email"]
    instance.save(update_fields=["email"])
    return {"email": instance.email}


CHANGE_EMAIL = ServiceSpec(
    service=change_email,
    instance_selector_spec=SelectorSpec(
        kind=SelectorKind.RETRIEVE,
        selector=find_account,
        reads=Parameters.of(Parameter("username", "string", required=True)),
    ),
    validator=FormValidator(EmailForm),
    preconditions=[still_open],
    permissions=[MayChangeEmail()],
)


def do_nothing(**pool: Any) -> None:
    """Stands where the service stood."""


def check_only(spec: ServiceSpec) -> ServiceSpec:
    """Everything ``spec`` asks before its service, and nothing after it."""
    return kernel_spec(spec).derive(
        service=do_nothing, presenter=None, output_selector_spec=None, allow_none=True
    )


def checked_first(tool: ToolsetTool[Any], checks: SpecToolset) -> ToolsetTool[Any]:
    existing = tool.args_validator_func

    async def validate(ctx: RunContext[Any], /, **arguments: Any) -> None:
        if existing is not None:
            answer = existing(ctx, **arguments)
            if inspect.isawaitable(answer):
                await answer
        try:
            await checks.call_tool(tool.tool_def.name, arguments, ctx, tool)
        except PermissionCheckDenied as refused:
            if refused.stage != "caller":
                raise
            raise ToolFailed(str(refused)) from refused

    return replace(tool, args_validator_func=validate)


# Give this one the served toolset's tool_server_arguments and exception_map.
checks = SpecToolset({"change_email": check_only(CHANGE_EMAIL)}, docstring_descriptions=True)


class EmailToolset(SpecToolset):
    async def get_tools(self, ctx: RunContext[Any]) -> dict[str, ToolsetTool[Any]]:
        tools = await super().get_tools(ctx)
        if "change_email" in tools:
            tools["change_email"] = checked_first(tools["change_email"], checks)
        return tools


toolset = EmailToolset({"change_email": CHANGE_EMAIL}, docstring_descriptions=True)
# --8<-- [end:recipe]

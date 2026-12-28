from __future__ import annotations

# --8<-- [start:recipe]
import inspect
from collections.abc import Callable
from dataclasses import replace
from typing import Any

from asgiref.sync import sync_to_async
from django.contrib.auth import get_user_model
from django_service_specs import Parameter, Parameters, PermissionCheck, ServiceError, ServiceSpec
from pydantic_ai import ModelRetry, RunContext, ToolFailed
from pydantic_ai.toolsets import ToolsetTool

from django_spec_agents.spec_tools import SpecToolset


class IsStaff(PermissionCheck):
    def has_permission(self, principal: Any, spec: Any) -> bool:
        return principal.is_staff


def why_not(username: str) -> str | None:
    """The one rule, read by the service and by the check before it."""
    if get_user_model().objects.filter(username=username, is_superuser=True).exists():
        return "This is an administrator's account, and an administrator closes it by hand."
    return None


def close_account(*, username: str) -> dict[str, str]:
    """Close an account."""
    if reason := why_not(username):
        raise ServiceError(reason)
    get_user_model().objects.filter(username=username).update(is_active=False)
    return {"closed": username}


CLOSE_ACCOUNT = ServiceSpec(
    service=close_account,
    reads=Parameters.of(Parameter("username", "string", required=True)),
    permissions=[IsStaff()],
)


def closable(ctx: RunContext[Any], arguments: dict[str, Any]) -> None:
    username = arguments.get("username")
    if username is None or not ctx.deps.user.is_staff:
        return  # The call itself refuses both, and this runs before its permission checks.
    if not get_user_model().objects.filter(username=username).exists():
        raise ModelRetry(f"No account is called {username}. Ask the user which one they mean.")
    if reason := why_not(username):
        raise ToolFailed(reason)


def checked_first(
    tool: ToolsetTool[Any], check: Callable[[RunContext[Any], dict[str, Any]], None]
) -> ToolsetTool[Any]:
    existing = tool.args_validator_func

    async def validate(ctx: RunContext[Any], /, **arguments: Any) -> None:
        if existing is not None:
            answer = existing(ctx, **arguments)
            if inspect.isawaitable(answer):
                await answer
        await sync_to_async(check)(ctx, arguments)

    return replace(tool, args_validator_func=validate)


class AccountsToolset(SpecToolset):
    async def get_tools(self, ctx: RunContext[Any]) -> dict[str, ToolsetTool[Any]]:
        tools = await super().get_tools(ctx)
        if "close_account" in tools:
            tools["close_account"] = checked_first(tools["close_account"], closable)
        return tools


toolset = AccountsToolset({"close_account": CLOSE_ACCOUNT}, docstring_descriptions=True)
# --8<-- [end:recipe]

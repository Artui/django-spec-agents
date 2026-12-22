from __future__ import annotations

from collections.abc import Callable
from typing import Any, TypeVar

from django_spec_agents.registry.tool_registry import ToolRegistry
from django_spec_agents.registry.types.tool_spec import ToolSpec
from django_spec_agents.registry.utils import first_doc_paragraph
from django_spec_agents.types.schema_strategy import SchemaStrategy
from django_spec_agents.types.tool_category import ToolCategory

F = TypeVar("F", bound=Callable[..., Any])


def tool(
    registry: ToolRegistry,
    *,
    name: str | None = None,
    description: str | None = None,
    destructive: bool = False,
    category: ToolCategory = ToolCategory.OTHER,
    confirm: str | None = None,
    summary: str | None = None,
    summary_template: str | None = None,
    schema_strategy: SchemaStrategy | None = None,
) -> Callable[[F], F]:
    """Register the decorated callable on ``registry`` as a tool.

    ``name`` defaults to the function's name and ``description`` to the first
    paragraph of its docstring. ``confirm`` is the confirmation prompt for a
    destructive tool, ``summary`` a short display label and ``summary_template``
    a label with ``{name}`` placeholders filled from the call's arguments; each
    reaches the client as the matching ``x-*`` schema key. ``schema_strategy`` overrides the
    registry's for this tool's schema; ``None`` keeps the registry's.
    """

    def _decorator(fn: F) -> F:
        spec = ToolSpec(
            name=name or getattr(fn, "__name__", "<anonymous>"),
            fn=fn,
            description=description if description is not None else first_doc_paragraph(fn),
            destructive=destructive,
            category=category,
            confirm=confirm,
            summary=summary,
            summary_template=summary_template,
            schema_strategy=schema_strategy,
        )
        registry.register(spec)
        return fn

    return _decorator


__all__ = ["tool"]

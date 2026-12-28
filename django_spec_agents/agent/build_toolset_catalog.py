from __future__ import annotations

from typing import Any

from pydantic_ai.toolsets.function import FunctionToolset

from django_spec_agents.agent.build_tool_catalog import _entry, _with_arguments


def build_toolset_catalog(toolset: FunctionToolset[Any]) -> list[dict[str, Any]]:
    """The entries ``build_tool_catalog`` would give the tools of one ``FunctionToolset``.

    For a toolset a project attaches to the run itself, such as the one ``authoring_toolset``
    returns. Each entry has ``name``, ``summary`` (the prettified name), ``description`` and
    ``arguments`` as described there, in the toolset's own order. It needs no run and calls no
    tool. pydantic-ai drops an argument's own ``Field(title=...)`` from a tool's schema, so such a
    title is not in the entry.

    Pass only a toolset the caller's run is offered: every tool in it is listed, whatever its
    ``prepare`` function would hide in a run. When you add the entries to a catalog, keep the entry
    a name already has.
    """
    entries = []
    for tool in toolset.tools.values():
        entry = _entry(tool.name, None, tool.description)
        entries.append(_with_arguments(entry, tool.function_schema.json_schema))
    return entries


__all__ = ["build_toolset_catalog"]

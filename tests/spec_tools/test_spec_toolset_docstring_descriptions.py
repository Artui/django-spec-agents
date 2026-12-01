from __future__ import annotations

import functools
import warnings
from typing import Any

import pytest
from django_service_specs import ServiceSpec, Unrestricted

from django_spec_agents.integrations.build_spec_capability import build_spec_capability
from django_spec_agents.spec_tools import SpecCapability, SpecToolset
from django_spec_agents.spec_tools.spec_toolset import UndescribedToolWarning


def _ping(user: Any, loud: bool = False) -> dict[str, bool]:
    """Ping the server."""
    return {"ok": True}


def _spec(service: Any = _ping) -> ServiceSpec:
    return ServiceSpec(service=service, permissions=[Unrestricted()], atomic=False)


async def _description(toolset: SpecToolset, name: str = "ping") -> str | None:
    return (await toolset.get_tools(None))[name].tool_def.description


async def test_a_docstring_is_not_a_description_by_default() -> None:
    with pytest.warns(UndescribedToolWarning, match="docstring_descriptions=True"):
        toolset = SpecToolset({"ping": _spec()})

    assert await _description(toolset) is None


def _undocumented(user: Any) -> None:
    return None


def test_an_opted_in_spec_without_a_docstring_is_warned_about_as_such() -> None:
    with pytest.warns(UndescribedToolWarning, match="and the spec has no docstring") as caught:
        SpecToolset({"ping": _spec(_undocumented)}, docstring_descriptions=True)

    assert "docstring_descriptions=True" not in str(caught[0].message)


async def test_docstring_descriptions_reads_the_callables_docstring() -> None:
    with warnings.catch_warnings():
        warnings.simplefilter("error", UndescribedToolWarning)
        toolset = SpecToolset({"ping": _spec()}, docstring_descriptions=True)

    assert await _description(toolset) == "Ping the server."


async def test_a_partial_is_described_by_the_function_it_wraps() -> None:
    toolset = SpecToolset(
        {"ping": _spec(functools.partial(_ping, loud=True))}, docstring_descriptions=True
    )

    assert await _description(toolset) == "Ping the server."


async def test_an_explicit_description_wins_over_the_docstring() -> None:
    toolset = SpecToolset(
        {"ping": _spec()}, descriptions={"ping": "Check it is up."}, docstring_descriptions=True
    )

    assert await _description(toolset) == "Check it is up."


async def test_the_capability_passes_the_opt_in_to_its_toolset() -> None:
    capability = SpecCapability({"ping": _spec()}, docstring_descriptions=True)

    assert await _description(capability.get_toolset()) == "Ping the server."


async def test_build_spec_capability_passes_the_opt_in_to_its_toolset() -> None:
    capability = build_spec_capability({"ping": _spec()}, docstring_descriptions=True)

    assert await _description(capability.get_toolset()) == "Ping the server."


async def test_build_spec_capability_leaves_the_docstring_out_by_default() -> None:
    with pytest.warns(UndescribedToolWarning):
        capability = build_spec_capability({"ping": _spec()})

    assert await _description(capability.get_toolset()) is None

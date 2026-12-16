from __future__ import annotations

from typing import Any

import pytest
from django_service_specs import SpecRegistry

from django_spec_agents.integrations.resolve_spec_mapping import resolve_spec_mapping
from django_spec_agents.integrations.types.spec_source import SpecSource
from tests.integrations.kernel_specs import open_spec


def test_a_plain_mapping_passes_through_unchanged() -> None:
    specs = {"ping": open_spec()}
    assert resolve_spec_mapping(specs) is specs


def test_a_registry_is_unwrapped_to_its_mapping() -> None:
    registry = SpecRegistry()
    spec = open_spec()
    registry.register("ping", spec)

    assert resolve_spec_mapping(registry) == {"ping": spec}


def test_a_registry_and_its_dict_resolve_identically() -> None:
    registry = SpecRegistry()
    registry.register("ping", open_spec())

    assert resolve_spec_mapping(registry) == resolve_spec_mapping(registry.specs())


def test_an_empty_registry_resolves_to_an_empty_mapping() -> None:
    assert resolve_spec_mapping(SpecRegistry()) == {}


def test_registration_order_survives() -> None:
    registry = SpecRegistry()
    registry.register("b", open_spec())
    registry.register("a", open_spec())

    assert list(resolve_spec_mapping(registry)) == ["b", "a"]


class TestSpecSourceProtocol:
    """The substrate names no spec library's type — the registry is matched by shape."""

    def test_a_registry_satisfies_it(self) -> None:
        assert isinstance(SpecRegistry(), SpecSource)

    def test_a_dict_does_not(self) -> None:
        # This is what makes "either a mapping or a registry" decidable at all.
        assert not isinstance({}, SpecSource)

    def test_any_object_with_specs_satisfies_it(self) -> None:
        """Structural, not nominal — nothing here imports SpecRegistry."""

        class _Stand_in:
            def specs(self) -> dict[str, Any]:
                return {"ping": open_spec()}

        assert isinstance(_Stand_in(), SpecSource)
        assert list(resolve_spec_mapping(_Stand_in())) == ["ping"]


class _Proxy:
    def __init__(self, target: Any) -> None:
        self.target = target

    def __getattr__(self, name: str) -> Any:
        return getattr(self.target, name)


def test_a_registry_behind_a_forwarding_proxy_is_unwrapped() -> None:
    registry = SpecRegistry()
    spec = open_spec()
    registry.register("ping", spec)

    assert resolve_spec_mapping(_Proxy(registry)) == {"ping": spec}


@pytest.mark.parametrize("value", [None, "ping"])
def test_a_mapping_with_a_specs_attribute_that_is_not_callable_passes_through(
    value: object,
) -> None:
    tagged = type("_Tagged", (dict,), {"specs": value})(ping=open_spec())

    assert resolve_spec_mapping(tagged) is tagged


def test_iterating_a_registry_would_not_give_names() -> None:
    """The reason this helper is public rather than inlined in the builder."""
    registry = SpecRegistry()
    registry.register("ping", open_spec())

    assert [type(entry).__name__ for entry in registry] == ["RegisteredSpec"]
    assert list(resolve_spec_mapping(registry)) == ["ping"]

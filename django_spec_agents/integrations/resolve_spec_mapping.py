from __future__ import annotations

from collections.abc import Mapping
from typing import Any, cast

from django_spec_agents.integrations.types.spec_source import SpecSource


def resolve_spec_mapping(specs: Mapping[str, Any] | SpecSource) -> Mapping[str, Any]:
    """Return the ``name -> spec`` mapping, whether given one or a registry.

    A [`SpecSource`][django_spec_agents.integrations.types.spec_source.SpecSource]
    is recognised structurally, by having a callable ``specs`` attribute. The attribute is read
    itself, since a ``__getattr__`` proxy fails ``isinstance`` against a protocol.

    Public because a transport needs the same normalisation *before*
    [`build_spec_capability`][django_spec_agents.integrations.build_spec_capability.build_spec_capability]
    runs, when it reserves each tool name for collision detection: iterating a
    registry yields ``RegisteredSpec`` records rather than names, so a transport
    that iterated the raw argument would fill its set with dataclasses and
    silently stop detecting collisions.
    """
    source = getattr(specs, "specs", None)
    return source() if callable(source) else cast("Mapping[str, Any]", specs)


__all__ = ["resolve_spec_mapping"]

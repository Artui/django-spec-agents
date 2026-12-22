from __future__ import annotations

from django_spec_agents.persistence.utils import safe_namespace_segment

_AGENT_NAMESPACE_PREFIX = "agent-"


def memory_namespace_for_agent(handle: str) -> str:
    """The ``namespace`` a named agent's own memory is under: ``agent-<handle>``.

    It never meets a user's, whose prefix is another. A run's resolver is
    [`memory_namespace_for_run`][django_spec_agents.memory_namespace_for_run]; this
    one is for a page that shows an agent's memory outside any run.
    """
    return safe_namespace_segment(_AGENT_NAMESPACE_PREFIX, handle)


__all__ = ["memory_namespace_for_agent"]

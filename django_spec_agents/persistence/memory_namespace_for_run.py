from __future__ import annotations

from typing import Any

from django_spec_agents.persistence.memory_namespace_for_agent import memory_namespace_for_agent
from django_spec_agents.persistence.memory_namespace_for_user import memory_namespace_for_user
from django_spec_agents.utils import acting_agent


def memory_namespace_for_run(deps: Any) -> str:
    """The ``namespace`` for ``pydantic_ai_harness.memory.Memory``, from the run's deps.

    A run as a named agent uses the agent's own memory, whoever it works for; any
    other run uses its user's, as
    [`memory_namespace_for_user`][django_spec_agents.memory_namespace_for_user] does::

        Memory(store, namespace=lambda ctx: memory_namespace_for_run(ctx.deps))

    So everyone who talks to a named agent reads and writes one memory. The user's own is
    out of its reach unless the host mounts a second capability on it.
    """
    agent = acting_agent(deps)
    if agent is None:
        return memory_namespace_for_user(deps.user)
    handle, _ = agent
    return memory_namespace_for_agent(handle)


__all__ = ["memory_namespace_for_run"]

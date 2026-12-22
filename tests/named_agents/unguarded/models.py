from __future__ import annotations

from django_spec_agents.named_agents import AbstractNamedAgent
from django_spec_agents.work_items import AbstractWorkItem


class UnguardedAgent(AbstractNamedAgent):
    """Installed with no policy, identity resolver or sponsor: the system checks refuse it."""


class UnguardedWork(AbstractWorkItem):
    """Installed with no named agent model or queue: the system checks refuse it."""

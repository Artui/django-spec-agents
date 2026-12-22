from __future__ import annotations

from django_spec_agents.named_agents import AbstractNamedAgent


class UnguardedAgent(AbstractNamedAgent):
    """Installed with no policy, identity resolver or sponsor: the system checks refuse it."""

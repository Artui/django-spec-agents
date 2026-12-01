from __future__ import annotations

from django_spec_agents.connectors import AbstractConnector


class UnguardedConnector(AbstractConnector):
    """Installed with no policy: the system check refuses it."""

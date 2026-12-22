from __future__ import annotations

from enum import Enum


class CredentialHolder(Enum):
    """Whose credential a connector connects with."""

    REQUESTER = "requester"
    """The person the run is for. A named agent working for no one is refused."""

    AGENT = "agent"
    """The named agent that acts, or the run's user in a run with none."""

    SHARED = "shared"
    """The connector's own, one for everyone."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Any, Protocol, TypeVar

from django.db import models
from django.http import HttpRequest

NamedAgentT = TypeVar("NamedAgentT", bound=models.Model)


class NamedAgentPolicy(Protocol[NamedAgentT]):
    """Who sees, addresses and edits which named agents, and whose sponsor still counts."""

    def visible(self, request: HttpRequest) -> Iterable[NamedAgentT]:
        """Every named agent the caller may see, disabled ones too."""
        ...

    def can_mention(self, request: HttpRequest, agent: NamedAgentT) -> bool:
        """Whether the caller may address `agent`, which has it work for them."""
        ...

    def can_delegate(self, chain: Sequence[Any], agent: NamedAgentT) -> bool:
        """Whether the principals of `chain`, the actor first, may hand work to `agent`."""
        ...

    def can_write(self, request: HttpRequest, agent: NamedAgentT) -> bool:
        """Whether the caller may save `agent`, a new unsaved one or an existing row."""
        ...

    def sponsor_valid(self, agent: NamedAgentT) -> bool:
        """Whether `agent.sponsor` may still answer for it; `False` stops the agent.

        Asked each time the agent is resolved, once its sponsor is known to be active, so it is
        where the host says what losing access means, such as leaving the team.
        """
        ...

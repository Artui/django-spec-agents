from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Any

from django.conf import settings
from django.db import models
from django.http import HttpRequest

from django_spec_agents.named_agents import (
    AbstractNamedAgent,
    AgentIdentityResolver,
    NamedAgentPolicy,
)


class Bot(models.Model):
    """What an agent acts as here: no user row, and no user model's attributes but `is_active`."""

    key = models.CharField(max_length=50, unique=True)
    is_active = models.BooleanField(default=True)
    may_refund = models.BooleanField(default=False)


class TeamAgent(AbstractNamedAgent):
    """A named agent its sponsor answers for, while the sponsor is on the team."""

    sponsor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)

    @classmethod
    def agent_policy(cls) -> NamedAgentPolicy[TeamAgent]:
        return TeamPolicy()

    @classmethod
    def identity_resolver(cls) -> AgentIdentityResolver:
        return BotIdentities()


class BotIdentities:
    def principal_for(self, agent: Any) -> Any:
        return None if agent.identity_key == "nobody" else Bot.objects.get(key=agent.identity_key)


class TeamPolicy:
    """The team is everyone whose email is set; a sponsor leaves it by losing theirs."""

    def visible(self, request: HttpRequest) -> Iterable[TeamAgent]:
        return TeamAgent.objects.all()

    def can_mention(self, request: HttpRequest, agent: TeamAgent) -> bool:
        return bool(request.user.email)

    def can_delegate(self, chain: Sequence[Any], agent: TeamAgent) -> bool:
        return True

    def can_write(self, request: HttpRequest, agent: TeamAgent) -> bool:
        return request.user == agent.sponsor

    def sponsor_valid(self, agent: TeamAgent) -> bool:
        return bool(agent.sponsor.email)

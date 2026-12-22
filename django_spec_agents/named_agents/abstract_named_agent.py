from __future__ import annotations

from typing import Any, Self

from django.core.validators import RegexValidator
from django.db import models

from django_spec_agents.named_agents.types.agent_identity_resolver import AgentIdentityResolver
from django_spec_agents.named_agents.types.max_handle_length import MAX_HANDLE_LENGTH
from django_spec_agents.named_agents.types.named_agent_policy import NamedAgentPolicy


class AbstractNamedAgent(models.Model):
    """A persistent agent that acts as itself: a handle, a configuration, an identity, a sponsor.

    The consumer subclasses it, declares `sponsor`, a foreign key to whoever answers for the
    agent, and returns its policy from `agent_policy()` and its identities from
    `identity_resolver()`; a system check refuses a model that leaves one out. `agent_id` names
    the configuration it runs, which many named agents may share. `handle` keys its memory, which
    outlives it: clear `memory_namespace_for_agent(handle)` when you delete an agent.
    """

    sponsor: Any

    handle = models.CharField(
        max_length=MAX_HANDLE_LENGTH,
        unique=True,
        validators=[
            RegexValidator(
                r"\A[a-z0-9][a-z0-9_-]*\Z",
                "A handle is lowercase letters, digits, hyphens and underscores, and starts "
                "with a letter or a digit.",
            )
        ],
    )
    agent_id = models.CharField(max_length=255)
    identity_key = models.CharField(max_length=255)
    enabled = models.BooleanField(default=True)
    paused_reason = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True

    @classmethod
    def agent_policy(cls) -> NamedAgentPolicy[Self] | None:
        """The policy every read, mention and write goes through; `None` fails the system check."""
        return None

    @classmethod
    def identity_resolver(cls) -> AgentIdentityResolver | None:
        """What turns `identity_key` into a principal; `None` fails the system check."""
        return None

    def save(self, *args: Any, **kwargs: Any) -> None:
        """Save, refusing a malformed `handle` with `ValidationError`."""
        handle: Any = type(self)._meta.get_field("handle")
        handle.clean(self.handle, self)
        super().save(*args, **kwargs)

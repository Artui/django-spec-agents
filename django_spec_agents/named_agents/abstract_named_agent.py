from __future__ import annotations

from typing import Any, Self

from django.core.exceptions import ValidationError
from django.core.validators import RegexValidator
from django.db import models

from django_spec_agents.named_agents.types.agent_identity_resolver import AgentIdentityResolver
from django_spec_agents.named_agents.types.max_handle_length import MAX_HANDLE_LENGTH
from django_spec_agents.named_agents.types.named_agent_policy import NamedAgentPolicy
from django_spec_agents.named_agents.utils import sponsor_answers, written_agents


class AbstractNamedAgent(models.Model):
    """A persistent agent that acts as itself: a handle, a configuration, an identity, a sponsor.

    The consumer subclasses it, declares `sponsor`, a foreign key to whoever answers for the
    agent, and returns its policy from `agent_policy()` and its identities from
    `identity_resolver()`; a system check refuses a model that leaves one out. `agent_id` names
    the configuration it runs, which many named agents may share. `handle` keys its memory, which
    outlives it: clear `memory_namespace_for_agent(handle)` when you delete an agent.

    The `charter_` fields bound it. `charter_tools` names the tools it may call in a standing
    duty, work that no person asked for: empty, the default, permits none. `charter_run_usd` and
    `charter_day_usd` cap what it spends in a run and in a UTC day, whoever it works for, and
    need `spend_store()`. After `charter_max_failures` failed duties in a row, which
    `charter_failures` counts, it is disabled; `None` never does that.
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
    charter_tools = models.JSONField(default=list, blank=True)
    charter_run_usd = models.DecimalField(max_digits=12, decimal_places=4, null=True, blank=True)
    charter_day_usd = models.DecimalField(max_digits=12, decimal_places=4, null=True, blank=True)
    charter_max_failures = models.PositiveSmallIntegerField(default=3, null=True, blank=True)
    charter_failures = models.PositiveSmallIntegerField(default=0, editable=False)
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

    @classmethod
    def spend_store(cls) -> Any:
        """The harness `BatchSpendStore` the charter's ceilings count in, as `DefaultSpendStore`.

        `None`, the default, refuses every run of an agent that has a ceiling.
        """
        return None

    def clean(self) -> None:
        """Refuse enabling a disabled agent whose sponsor may not answer for it."""
        super().clean()
        self._enabling()

    def _enabling(self, using: str | None = None) -> bool:
        rows = written_agents(type(self))
        rows = rows if using is None else rows.using(using)
        if not self.enabled or not rows.filter(pk=self.pk, enabled=False).exists():
            return False
        if not sponsor_answers(self):
            raise ValidationError(
                {"enabled": "Name a sponsor who may answer for this agent to enable it."}
            )
        return True

    def save(self, *args: Any, **kwargs: Any) -> None:
        """Save, refusing with `ValidationError` a malformed `handle`, or to enable a disabled
        agent whose sponsor may not answer for it. Enabling one clears why it was paused."""
        handle: Any = type(self)._meta.get_field("handle")
        handle.clean(self.handle, self)
        fields = kwargs.get("update_fields")
        if (fields is None or "enabled" in fields) and self._enabling(kwargs.get("using")):
            self.paused_reason, self.charter_failures = "", 0
            if fields is not None:
                kwargs["update_fields"] = {*fields, "paused_reason", "charter_failures"}
        super().save(*args, **kwargs)

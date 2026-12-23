from __future__ import annotations

from typing import Any, Self

from django.core.exceptions import ValidationError
from django.core.validators import RegexValidator
from django.db import connections, models, router, transaction

from django_spec_agents.named_agents.types.agent_identity_resolver import AgentIdentityResolver
from django_spec_agents.named_agents.types.max_handle_length import MAX_HANDLE_LENGTH
from django_spec_agents.named_agents.types.named_agent_policy import NamedAgentPolicy
from django_spec_agents.named_agents.utils import sponsor_answers

_SAVE_ARGUMENTS = ("force_insert", "force_update", "using", "update_fields")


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
    _read_enabled: bool | None = None
    _read_reason: str | None = ""
    _enabled_over: tuple[Any, ...] = ()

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

    @classmethod
    def from_db(cls, db: str | None, field_names: Any, values: Any, **kwargs: Any) -> Self:
        """Load a row, remembering whether it was enabled and why not: see `save`."""
        agent = super().from_db(db, field_names, values, **kwargs)
        agent._read_enabled = agent.__dict__.get("enabled")
        agent._read_reason = agent.__dict__.get("paused_reason")
        return agent

    def refresh_from_db(self, *args: Any, **kwargs: Any) -> None:
        """Reload the row, remembering whether it is enabled and why not: see `save`."""
        super().refresh_from_db(*args, **kwargs)
        fields = args[1] if len(args) > 1 else kwargs.get("fields")
        if fields is None or "enabled" in fields:
            self._read_enabled = self.enabled
        if fields is None or "paused_reason" in fields:
            self._read_reason = self.paused_reason

    def clean(self) -> None:
        """Refuse enabling a disabled agent whose sponsor may not answer for it."""
        super().clean()
        self._enabling(self._rows(router.db_for_write(type(self), instance=self)).first())

    def _rows(self, using: str) -> Any:
        """This agent's row as `save` finds it, whatever the default manager hides."""
        return type(self)._base_manager.using(using).filter(pk=self.pk)

    def _locked_row(self, using: str) -> Any:
        """The row, held until the transaction ends; SQLite, with no row locks, holds the file."""
        rows = self._rows(using)
        if not connections[using].features.has_select_for_update:
            rows.update(enabled=models.F("enabled"))
        return next(iter(rows.select_for_update()), None)

    def _saw_enabled(self, row: Any) -> bool:
        """Read or saved as enabled, unless `row` is back as it was before: a rollback undid it."""
        return bool(self._read_enabled) and _pause_of(row) not in self._enabled_over

    def _enabling(self, row: Any) -> bool:
        if row is None or row.enabled or not self.enabled or self._saw_enabled(row):
            return False
        if not sponsor_answers(self):
            raise ValidationError(
                {"enabled": "Name a sponsor who may answer for this agent to enable it."}
            )
        return True

    def save(self, *args: Any, **kwargs: Any) -> None:
        """Save, refusing with `ValidationError` a malformed `handle`, or to enable a disabled
        agent whose sponsor may not answer for it. Enabling one clears why it was paused. An
        instance read before the agent was disabled neither enables it again nor changes why it
        was paused. The row is locked from the check to the end of the transaction."""
        handle: Any = type(self)._meta.get_field("handle")
        handle.clean(self.handle, self)
        kwargs.update(zip(_SAVE_ARGUMENTS, args, strict=False))
        fields = kwargs.get("update_fields")
        if fields is None or "enabled" in fields:
            using = kwargs.get("using") or router.db_for_write(type(self), instance=self)
            kwargs["using"] = using
            with transaction.atomic(using=using):
                self._settle_pause(self._locked_row(using), kwargs)
                super().save(**kwargs)
            self._read_enabled = self.enabled
        else:
            super().save(**kwargs)
        if fields is None or "paused_reason" in fields:
            self._read_reason = self.paused_reason

    def _settle_pause(self, row: Any, kwargs: dict[str, Any]) -> None:
        if self._enabling(row):
            self._enabled_over = (*self._enabled_over, _pause_of(row))
            self.paused_reason = self._read_reason = ""
            self.charter_failures = 0
            if kwargs.get("update_fields") is not None:
                also = {"paused_reason", "charter_failures", "sponsor", "updated_at"}
                kwargs["update_fields"] = {*kwargs["update_fields"], *also}
        elif row is not None:
            self.charter_failures = row.charter_failures
            if not row.enabled:
                if self._saw_enabled(row) or self.paused_reason == self._read_reason:
                    self.paused_reason = self._read_reason = row.paused_reason
                self.enabled = False


def _pause_of(row: Any) -> tuple[Any, str]:
    """What tells one pause from the next: every save that enables an agent moves `updated_at`."""
    return row.updated_at, row.paused_reason

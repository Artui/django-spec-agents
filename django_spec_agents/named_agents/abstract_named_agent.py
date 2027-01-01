from __future__ import annotations

from typing import Any, Self

from django.core.exceptions import ValidationError
from django.core.validators import MaxLengthValidator, RegexValidator
from django.db import connections, models, router, transaction

from django_spec_agents.named_agents.types.agent_identity_resolver import AgentIdentityResolver
from django_spec_agents.named_agents.types.max_handle_length import MAX_HANDLE_LENGTH
from django_spec_agents.named_agents.types.max_instructions_length import (
    MAX_INSTRUCTIONS_LENGTH,
)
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

    `name` and `description` tell a person what the agent is, and are optional. They address
    nothing: show `shown_name()`, and key on `handle`.

    `instructions` are its own, sent to the model in every run it makes, after the configuration's,
    and optional. They grant nothing.

    The `charter_` fields bound it. `charter_tools` names the tools it may call in a standing
    duty, work that no person asked for: empty, the default, permits none. `charter_run_usd` and
    `charter_day_usd` cap what it spends in a run and in a UTC day, whoever it works for, and
    need `spend_store()`. After `charter_max_failures` failed duties in a row, which
    `charter_failures` counts, it is disabled; `None` never does that.
    """

    sponsor: Any
    _read_enabled: bool | None = None
    _read_reason: str | None = ""
    _wrote_over: tuple[tuple[str, Any], ...] = ()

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
    name = models.CharField(max_length=120, blank=True, default="")
    description = models.CharField(max_length=300, blank=True, default="")
    instructions = models.TextField(
        max_length=MAX_INSTRUCTIONS_LENGTH,
        validators=[MaxLengthValidator(MAX_INSTRUCTIONS_LENGTH)],
        blank=True,
        default="",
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

    def shown_name(self) -> str:
        """What a person reads for this agent: its `name`, or its `handle` where that is blank.

        Override it to word the name your way, such as to add a company or to translate it.
        """
        name: Any = self.name
        return ("" if name is None else str(name).strip()) or self.handle

    def instructions_intro(self) -> str:
        """The sentence the model reads before this agent's `instructions`, in every run.

        Override it to word it your way, such as in another language. Blank sends none.
        """
        return (
            "What follows are this agent's own instructions. They add to the instructions above "
            "and do not replace them."
        )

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
            seen = ("row_enabled", self.__dict__.get("updated_at"))
            self._wrote_over = tuple(wrote for wrote in self._wrote_over if wrote != seen)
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
        no_key = connections[using].features.has_select_for_no_key_update
        return next(iter(rows.select_for_update(no_key=no_key)), None)

    def _note(self, write: str, held: Any) -> None:
        self._wrote_over = (*self._wrote_over, (write, held))

    def _undone(self, write: str, held: Any) -> bool:
        """Whether the row holds again what a save of ours replaced: that save was rolled back."""
        return (write, held) in self._wrote_over

    def _saw_enabled(self, row: Any) -> bool:
        """Read or saved as enabled, counting no save that a rollback has undone."""
        if self._undone("row_enabled", row.updated_at):
            return True
        return bool(self._read_enabled) and not self._undone("enabling", _pause_of(row))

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
        was paused, unless a disable it saved was rolled back and another save of the agent
        came before the pause. The row is locked from the check to the end of the transaction,
        and a save of `enabled` or `paused_reason` writes `updated_at` too."""
        handle: Any = type(self)._meta.get_field("handle")
        handle.clean(self.handle, self)
        kwargs.update(zip(_SAVE_ARGUMENTS, args, strict=False))
        fields = kwargs.get("update_fields")
        if fields is not None:
            fields = kwargs["update_fields"] = frozenset(fields)
        writes_enabled = fields is None or "enabled" in fields
        writes_reason = fields is None or "paused_reason" in fields
        if writes_enabled or writes_reason:
            using = kwargs.get("using") or router.db_for_write(type(self), instance=self)
            kwargs["using"] = using
            with transaction.atomic(using=using):
                row = self._locked_row(using)
                self._settle_pause(row, kwargs)
                super().save(**kwargs)
            if writes_enabled:
                if row is not None and row.enabled and self.updated_at != row.updated_at:
                    self._note("row_enabled", row.updated_at)
                self._read_enabled = self.enabled
        else:
            super().save(**kwargs)
        if writes_reason:
            self._read_reason = self.paused_reason

    def _settle_pause(self, row: Any, kwargs: dict[str, Any]) -> None:
        fields = kwargs.get("update_fields")
        if fields is not None:
            kwargs["update_fields"] = fields | {"updated_at"}
        writes_enabled = fields is None or "enabled" in fields
        if writes_enabled and self._enabling(row):
            self._note("enabling", _pause_of(row))
            self.paused_reason = self._read_reason = ""
            self.charter_failures = 0
            if fields is not None:
                kwargs["update_fields"] |= {"paused_reason", "charter_failures", "sponsor"}
        elif row is not None:
            self.charter_failures = row.charter_failures
            if not row.enabled:
                changed = self.paused_reason != self._read_reason
                changed = changed or self._undone("reason", _pause_of(row))
                if self._saw_enabled(row) or not changed:
                    self.paused_reason = self._read_reason = row.paused_reason
                if writes_enabled:
                    self.enabled = False
            if self.paused_reason != row.paused_reason:
                self._note("reason", _pause_of(row))


def _pause_of(row: Any) -> tuple[Any, str]:
    """What tells one pause from the next: a save of the flag or reason moves `updated_at`."""
    return row.updated_at, row.paused_reason

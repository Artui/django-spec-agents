from __future__ import annotations

from collections.abc import Iterable
from typing import Any, Self

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models

from django_spec_agents.connectors.connector_url_refused_error import ConnectorUrlRefusedError
from django_spec_agents.connectors.types.approved_tool import ApprovedTool
from django_spec_agents.connectors.types.connector_limits import ConnectorLimits
from django_spec_agents.connectors.types.connector_policy import ConnectorPolicy
from django_spec_agents.connectors.types.credential_holder import CredentialHolder
from django_spec_agents.connectors.types.max_connector_name_length import (
    MAX_CONNECTOR_NAME_LENGTH,
)
from django_spec_agents.connectors.types.max_connector_url_length import (
    MAX_CONNECTOR_URL_LENGTH,
)
from django_spec_agents.connectors.url_policy import UrlPolicy
from django_spec_agents.utils import write_database

_SAVE_ARGUMENTS = ("force_insert", "force_update", "using", "update_fields")

# What a saved connector never changes, and what `save` and `clean` say to one who tries.
_FIXED = {
    "url": "A connector's URL cannot change: remove it and add it again.",
    "shared_credential": (
        "Whether a connector's credential is shared cannot change: remove it and add it again."
    ),
}


class AbstractConnector(models.Model):
    """A remote MCP server a user connected; the consumer subclasses it with its tenant relation.

    It holds no credential: the consumer's `CredentialStore` does. `allowed_tools` of `None`
    allows no tool, not every tool; `approved_tools` is the snapshot the user approved.
    """

    name = models.CharField(max_length=MAX_CONNECTOR_NAME_LENGTH)
    url = models.URLField(max_length=MAX_CONNECTOR_URL_LENGTH)
    enabled = models.BooleanField(default=True)
    shared_credential = models.BooleanField(default=False)
    allowed_tools = models.JSONField(null=True, blank=True, default=None)
    approved_tools = models.JSONField(blank=True, default=list)
    always_allowed_tools = models.JSONField(blank=True, default=list)
    created_by = models.ForeignKey(  # ty: ignore[deprecated]
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True

    @classmethod
    def connector_policy(cls) -> ConnectorPolicy[Self] | None:
        """The policy every read and write goes through; `None` fails the system check."""
        return None

    @classmethod
    def url_policy(cls) -> UrlPolicy:
        """Where this model's connectors may point, on save and on connect; override to widen."""
        return UrlPolicy()

    @classmethod
    def connector_limits(cls) -> ConnectorLimits:
        """The result ceiling and call deadline of this model's connectors; override to change."""
        return ConnectorLimits()

    def credential_holder(self) -> CredentialHolder:
        """Whose credential this connector connects with; override to let a named agent hold one."""
        if self.shared_credential:
            return CredentialHolder.SHARED
        return CredentialHolder.REQUESTER

    def save(self, *args: Any, **kwargs: Any) -> None:
        """Save, refusing a new URL the `url_policy` refuses, and with `ValidationError` a changed
        `url` or `shared_credential`: stored credentials and approved tools belong to them."""
        kwargs.update(zip(_SAVE_ARGUMENTS, args, strict=False))
        written = kwargs.get("update_fields")
        if written is not None:
            written = kwargs["update_fields"] = frozenset(written)
        fixed = [name for name in _FIXED if written is None or name in written]
        if fixed:
            using = kwargs.get("using") or write_database(self)
            self._check_fixed(fixed, using)
        super().save(**kwargs)

    def clean(self) -> None:
        """Report what `save` refuses as form errors on `url` and `shared_credential`."""
        super().clean()
        try:
            self._check_fixed(list(_FIXED), write_database(self))
        except ConnectorUrlRefusedError as error:
            raise ValidationError({"url": str(error)}) from None

    def _check_fixed(self, fields: list[str], using: str) -> None:
        """Refuse a change of `fields` on a stored row, or on a new one a URL the policy refuses."""
        stored = None
        if self.pk is not None:
            rows = type(self)._base_manager.using(using).filter(pk=self.pk)
            stored = rows.values(*_FIXED).first()
        if stored is None:
            type(self).url_policy().check_url(self.url)
            return
        changed = {name: _FIXED[name] for name in fields if getattr(self, name) != stored[name]}
        if changed:
            raise ValidationError(changed)

    def get_allowed_tools(self) -> frozenset[str]:
        """The tool names a run may offer; `None` stored reads as none."""
        return frozenset(self.allowed_tools or ())

    def get_approved_tools(self) -> tuple[ApprovedTool, ...]:
        """The approved snapshot, one entry per tool."""
        return tuple(
            ApprovedTool(
                name=entry["name"],
                schema_hash=entry["schema_hash"],
                view_uri=entry.get("view_uri"),
                app_only=entry.get("app_only", False),
                read_only=entry.get("read_only"),
            )
            for entry in self.approved_tools
        )

    def set_approved_tools(self, tools: Iterable[ApprovedTool]) -> None:
        """Replace the approved snapshot, leaving out each field an entry does not set."""
        self.approved_tools = [
            {"name": t.name, "schema_hash": t.schema_hash}
            | ({} if t.view_uri is None else {"view_uri": t.view_uri})
            | ({"app_only": True} if t.app_only else {})
            | ({} if t.read_only is None else {"read_only": t.read_only})
            for t in tools
        ]

    def get_always_allowed_tools(self) -> frozenset[str]:
        """The tool names the user chose to always allow; honoured only where the policy permits."""
        return frozenset(self.always_allowed_tools)

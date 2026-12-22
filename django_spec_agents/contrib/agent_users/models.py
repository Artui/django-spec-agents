from __future__ import annotations

from django.conf import settings
from django.db import models


class AgentUser(models.Model):
    """The profile marking a user as an agent's, found by the named agent's `identity_key`."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="agent_profile"
    )
    identity_key = models.CharField(max_length=255, unique=True)

    def __str__(self) -> str:
        return self.identity_key

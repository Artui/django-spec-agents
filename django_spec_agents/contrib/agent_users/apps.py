from __future__ import annotations

from django.apps import AppConfig


class AgentUsersConfig(AppConfig):
    """Opt-in app giving each named agent a plain user to act as."""

    name = "django_spec_agents.contrib.agent_users"
    label = "django_spec_agents_agent_users"
    default_auto_field = "django.db.models.BigAutoField"
    verbose_name = "django-spec-agents agent users"

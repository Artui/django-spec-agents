from __future__ import annotations

from typing import Any

from django.contrib.auth import get_user_model
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.db import router, transaction

from django_spec_agents.contrib.agent_users.models import AgentUser


def create_agent_user(identity_key: str, **fields: Any) -> AgentUser:
    """A new user with no password or permissions, and its profile; `fields` are set on the user."""
    model: Any = get_user_model()
    sign_in = model._meta.get_field(model.USERNAME_FIELD)
    user = model(**{sign_in.name: identity_key, **fields})
    try:
        sign_in.clean(getattr(user, sign_in.attname), user)
    except ValidationError as error:
        raise ImproperlyConfigured(
            f"{model._meta.label} refuses this {sign_in.name} for an agent's user: "
            f"{' '.join(error.messages)} Pass create_agent_user({sign_in.name}=...)."
        ) from error
    for flag in {"is_staff", "is_superuser"} & {field.name for field in model._meta.fields}:
        setattr(user, flag, False)
    user.set_unusable_password()
    with transaction.atomic(using=router.db_for_write(AgentUser)):
        user.save(force_insert=True)
        return AgentUser.objects.create(user=user, identity_key=identity_key)

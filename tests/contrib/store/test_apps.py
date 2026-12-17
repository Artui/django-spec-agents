from __future__ import annotations

import pytest
from django.apps import apps
from django.contrib.auth import get_user_model
from django.db.models.signals import post_delete

from django_spec_agents.contrib.store.models import StoredConversation
from tests.widgets.record.testapp.models import TeamWidget, TeamWidgetProxy

LABEL = "django_spec_agents_store"

# The eighteen models that own a table. ``StoredConversation.attachments`` goes
# through ``ConversationAttachment``, so Django creates no extra table for it.
MODELS = (
    "storedconversation",
    "storedmessage",
    "storedattachment",
    "conversationattachment",
    "storedrun",
    "storedstepevent",
    "storedsnapshot",
    "storedtooleffect",
    "storedmemory",
    "storedmemoryoperation",
    "storedthreadrun",
    "storedrunlog",
    "storedrunevent",
    "storedinboundmessage",
    "storedinboxclaim",
    "storedspendcounter",
    "storedspendmarker",
    "widgetattachment",
)


def test_the_app_is_labelled_after_the_package() -> None:
    config = apps.get_app_config(LABEL)
    assert config.name == "django_spec_agents.contrib.store"
    assert config.verbose_name == "django-spec-agents stores"


def test_the_eighteen_tables_are_named_from_the_label() -> None:
    config = apps.get_app_config(LABEL)
    tables = sorted(model._meta.db_table for model in config.get_models())
    assert tables == sorted(f"{LABEL}_{model}" for model in MODELS)


def test_the_fifteen_constraints_carry_the_packages_prefix() -> None:
    names = [
        constraint.name
        for model in apps.get_app_config(LABEL).get_models()
        for constraint in model._meta.constraints
    ]
    assert len(names) == 15
    assert all(name.startswith("django_spec_agents_") for name in names), names


def test_the_ten_named_indexes_are_derived_from_the_new_tables() -> None:
    # Django truncates an index name to its first eleven characters, so the name is ``django_spec``.
    names = [
        index.name
        for model in apps.get_app_config(LABEL).get_models()
        for index in model._meta.indexes
    ]
    assert len(names) == 10
    assert all(name.startswith("django_spec_") for name in names), names


@pytest.mark.parametrize("model", [TeamWidget, TeamWidgetProxy])
def test_a_widget_model_and_its_proxy_have_a_delete_receiver(model: type) -> None:
    assert post_delete.has_listeners(model)


@pytest.mark.parametrize("model", [get_user_model(), StoredConversation])
def test_a_model_that_is_no_widget_has_no_delete_receiver(model: type) -> None:
    assert not post_delete.has_listeners(model)

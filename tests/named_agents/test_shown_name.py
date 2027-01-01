from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from django.core.exceptions import ValidationError
from django.db import connection, models
from django.db.migrations.autodetector import MigrationAutodetector
from django.db.migrations.graph import MigrationGraph
from django.db.migrations.operations import AddField
from django.db.migrations.questioner import NonInteractiveMigrationQuestioner
from django.db.migrations.state import ModelState, ProjectState
from django.test.utils import isolate_apps
from django_service_specs import PrincipalUnavailable

from django_spec_agents.named_agents import AbstractNamedAgent
from django_spec_agents.named_agents.resolve_named_agent import resolve_named_agent
from tests.named_agents.testapp.models import TeamAgent

APP = "named_agents_testapp"


@pytest.fixture
def own_registry() -> Iterator[None]:
    """A registry of its own for the models a test declares."""
    with isolate_apps():
        yield


def host_model(*bases: type[Any], **attributes: Any) -> Any:
    """The concrete model a host would write, with `attributes` in its body."""
    meta = type("Meta", (), {"app_label": APP})
    body = {"__module__": __name__, "Meta": meta, **attributes}
    return type("HostAgent", bases or (AbstractNamedAgent,), body)


def test_an_agent_stores_a_name_and_a_description(triage: TeamAgent) -> None:
    triage.name, triage.description = "Invoice triage", "Sorts the invoices that came in."
    triage.full_clean()
    triage.save()

    stored = TeamAgent.objects.get()
    assert (stored.name, stored.description) == (
        "Invoice triage",
        "Sorts the invoices that came in.",
    )
    assert stored.shown_name() == "Invoice triage"


def test_both_are_optional_and_the_handle_is_shown_without_a_name(triage: TeamAgent) -> None:
    triage.full_clean()

    stored = TeamAgent.objects.get()
    assert (stored.name, stored.description) == ("", "")
    assert stored.shown_name() == "triage"


@pytest.mark.parametrize(("field", "limit"), [("name", 120), ("description", 300)])
def test_a_text_over_its_length_is_refused_in_a_form(
    triage: TeamAgent, field: str, limit: int
) -> None:
    setattr(triage, field, "a" * limit)
    triage.full_clean()

    setattr(triage, field, "a" * (limit + 1))
    with pytest.raises(ValidationError) as refused:
        triage.full_clean()
    assert list(refused.value.message_dict) == [field]


@pytest.mark.parametrize(
    ("name", "shown"), [("  ", "triage"), ("\n", "triage"), (" Invoice triage ", "Invoice triage")]
)
def test_white_space_is_no_name(name: str, shown: str) -> None:
    assert TeamAgent(handle="triage", name=name).shown_name() == shown


def test_the_name_is_no_address(triage: TeamAgent) -> None:
    TeamAgent.objects.update(name="helper")

    assert resolve_named_agent(TeamAgent, "triage")
    with pytest.raises(PrincipalUnavailable):
        resolve_named_agent(TeamAgent, "helper")


@pytest.mark.parametrize(
    "own",
    [
        models.CharField(max_length=40),
        models.CharField(max_length=500, null=True, blank=True),
        models.TextField(null=True),
    ],
    ids=["shorter", "longer-nullable", "text-nullable"],
)
@pytest.mark.parametrize("field", ["name", "description", "instructions"])
@pytest.mark.usefixtures("own_registry")
def test_a_field_the_host_declares_wins(own: Any, field: str) -> None:
    model = host_model(**{field: own.clone()})

    kept = model._meta.get_field(field)
    assert kept.deconstruct()[1:] == own.deconstruct()[1:]
    assert model.check() == []
    assert model(handle="triage", **{field: "Mine"}).shown_name() == (
        "Mine" if field == "name" else "triage"
    )


@pytest.mark.parametrize("empty", [None, "", "  "])
@pytest.mark.usefixtures("own_registry")
def test_a_host_field_that_is_empty_shows_the_handle(empty: str | None) -> None:
    model = host_model(name=models.CharField(max_length=40, null=True))

    assert model(handle="triage", name=empty).shown_name() == "triage"


@pytest.mark.usefixtures("own_registry")
def test_a_field_of_a_base_wins_only_when_it_is_listed_first() -> None:
    meta = type("Meta", (), {"app_label": APP, "abstract": True})
    body = {"__module__": __name__, "Meta": meta, "name": models.TextField(null=True)}
    titled = type("Titled", (models.Model,), body)

    last = host_model(AbstractNamedAgent, titled)
    assert last._meta.get_field("name").max_length == 120

    first = host_model(titled, AbstractNamedAgent, __qualname__="Other")
    assert isinstance(first._meta.get_field("name"), models.TextField)
    assert first.check() == []
    assert first(handle="triage").shown_name() == "triage"


@pytest.mark.usefixtures("own_registry")
def test_a_property_of_the_host_wins_and_adds_no_column() -> None:
    model = host_model(name=property(lambda self: f"The {self.handle} agent"))

    assert "name" not in [field.name for field in model._meta.get_fields()]
    assert model.check() == []
    assert model(handle="triage").shown_name() == "The triage agent"


@pytest.mark.usefixtures("own_registry")
def test_a_host_can_leave_them_out() -> None:
    model = host_model(name=None, description=None, instructions=None)

    assert not {"name", "description", "instructions"} & {
        field.name for field in model._meta.get_fields()
    }
    assert model.check() == []
    assert model(handle="triage").shown_name() == "triage"


@pytest.mark.usefixtures("own_registry")
def test_a_host_words_the_shown_name() -> None:
    def shown_name(self: Any) -> str:
        return f"{AbstractNamedAgent.shown_name(self)} (Acme)"

    model = host_model(shown_name=shown_name)

    assert model(handle="triage", name="Invoice triage").shown_name() == "Invoice triage (Acme)"
    assert model(handle="triage").shown_name() == "triage (Acme)"


@pytest.mark.django_db(transaction=True)
@pytest.mark.usefixtures("own_registry")
def test_the_migration_a_host_owes_keeps_the_agents_it_has() -> None:
    def state(model: Any) -> ProjectState:
        return ProjectState({(APP, "hostagent"): ModelState.from_model(model)})

    with isolate_apps():
        before = state(host_model(name=None, description=None, instructions=None))
    current = host_model()
    after = state(current)
    # Exits where `makemigrations` would have to ask for a default.
    asked, graph = NonInteractiveMigrationQuestioner(), MigrationGraph()
    graph.add_node((APP, "0001_initial"), None)
    (migration,) = MigrationAutodetector(before, after, asked).changes(graph)[APP]
    assert sorted(
        (type(operation), operation.name, operation.preserve_default)
        for operation in migration.operations
    ) == [(AddField, name, True) for name in ("description", "instructions", "name")]

    old, new = (each.apps.get_model(APP, "HostAgent") for each in (before, after))
    with connection.schema_editor() as editor:
        editor.create_model(old)
    try:
        old.objects.create(handle="triage", agent_id="support", identity_key="triage-bot")
        with connection.schema_editor() as editor:
            migration.apply(before.clone(), editor)

        agent = current.objects.get()
        assert (agent.name, agent.description, agent.instructions) == ("", "", "")
        assert agent.shown_name() == "triage"
        agent.agent_id = "billing"
        agent.save()
        assert list(new.objects.values_list("handle", "agent_id")) == [("triage", "billing")]
    finally:
        with connection.schema_editor() as editor:
            editor.delete_model(new)

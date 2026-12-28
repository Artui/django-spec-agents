from __future__ import annotations

from collections.abc import Callable, Iterable
from contextlib import AbstractContextManager
from typing import Any

import pytest
from django.core.exceptions import ValidationError
from django.db import router
from django.db.models import Manager
from django.utils.connection import ConnectionDoesNotExist

from django_spec_agents.connectors import (
    AbstractConnector,
    ApprovedTool,
    ConnectorUrlRefusedError,
    UrlPolicy,
    tool_schema_hash,
)
from tests.connectors.testapp.models import TenantConnector

URL = "https://mcp.example.com/mcp/"
MOVED = "https://other.example.com/mcp/"

CHANGES = [
    ("url", MOVED, "A connector's URL cannot change: remove it and add it again."),
    (
        "shared_credential",
        True,
        "Whether a connector's credential is shared cannot change: remove it and add it again.",
    ),
]


@pytest.fixture(autouse=True)
def _moved_resolves(dns: dict[str, list[str]]) -> None:
    dns["other.example.com"] = ["93.184.216.35"]


def test_the_abstract_model_carries_no_credential() -> None:
    fields = {field.name for field in AbstractConnector._meta.get_fields()}

    assert fields == {
        "name",
        "url",
        "enabled",
        "shared_credential",
        "allowed_tools",
        "approved_tools",
        "always_allowed_tools",
        "created_by",
        "created_at",
        "updated_at",
    }


def test_the_default_url_policy_is_https_to_global_addresses() -> None:
    assert AbstractConnector.url_policy() == UrlPolicy()
    assert AbstractConnector.connector_policy() is None


@pytest.mark.django_db
def test_a_new_connector_refuses_a_url_that_resolves_to_loopback(dns: dict[str, list[str]]) -> None:
    dns["mcp.example.com"] = ["127.0.0.1"]

    with pytest.raises(ConnectorUrlRefusedError, match="127.0.0.1"):
        TenantConnector.objects.create(name="remote", url=URL)

    assert not TenantConnector.objects.exists()


@pytest.mark.django_db
@pytest.mark.parametrize("update_fields", [None, ["enabled"], ["enabled", "url"]])
def test_a_save_that_keeps_the_url_resolves_nothing(
    dns: dict[str, list[str]], update_fields: list[str] | None
) -> None:
    connector = TenantConnector.objects.create(name="remote", url=URL)
    dns["mcp.example.com"] = ["127.0.0.1"]
    connector.enabled = False

    connector.save(update_fields=update_fields)
    connector.refresh_from_db()

    assert connector.enabled is False


@pytest.mark.django_db
@pytest.mark.parametrize(("field", "value", "message"), CHANGES)
def test_a_save_refuses_a_change_of_what_the_credentials_hang_on(
    field: str, value: Any, message: str
) -> None:
    connector = TenantConnector.objects.create(name="remote", url=URL)
    setattr(connector, field, value)

    with pytest.raises(ValidationError) as raised:
        connector.save()

    assert raised.value.message_dict == {field: [message]}
    connector.refresh_from_db()
    assert (connector.url, connector.shared_credential) == (URL, False)


@pytest.mark.django_db
@pytest.mark.parametrize(("field", "value", "message"), CHANGES)
def test_a_save_that_names_the_changed_field_is_refused(
    field: str, value: Any, message: str
) -> None:
    connector = TenantConnector.objects.create(name="remote", url=URL)
    setattr(connector, field, value)

    with pytest.raises(ValidationError, match=message):
        connector.save(update_fields=iter(["name", field]))


@pytest.mark.django_db
def test_turning_a_shared_credential_off_is_refused() -> None:
    connector = TenantConnector.objects.create(name="remote", url=URL, shared_credential=True)
    connector.shared_credential = False

    with pytest.raises(ValidationError, match="is shared cannot change"):
        connector.save()


@pytest.mark.django_db
def test_an_instance_built_over_a_saved_row_is_refused_too() -> None:
    saved = TenantConnector.objects.create(name="remote", url=URL)
    built = TenantConnector(pk=saved.pk, name="b", url=MOVED, created_at=saved.created_at)

    with pytest.raises(ValidationError, match="URL cannot change"):
        built.save()


@pytest.mark.django_db
@pytest.mark.parametrize("update_fields", [["enabled"], iter(["enabled"])])
def test_a_save_that_writes_neither_field_ignores_a_change_in_memory(
    update_fields: Iterable[str],
) -> None:
    connector = TenantConnector.objects.create(name="remote", url=URL)
    connector.url = MOVED
    connector.shared_credential = True
    connector.enabled = False

    connector.save(update_fields=update_fields)
    connector.refresh_from_db()

    assert connector.enabled is False
    assert (connector.url, connector.shared_credential) == (URL, False)


@pytest.mark.django_db
def test_update_fields_passed_by_position_counts() -> None:
    connector = TenantConnector.objects.create(name="remote", url=URL)
    connector.url = MOVED
    connector.enabled = False

    connector.save(False, False, None, ["enabled"])
    connector.refresh_from_db()

    assert (connector.url, connector.enabled) == (URL, False)


@pytest.mark.django_db
def test_a_save_compares_with_the_row_in_the_database_it_writes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connector = TenantConnector.objects.create(name="remote", url=URL)
    monkeypatch.setattr(router, "db_for_write", lambda *args, **kwargs: "elsewhere")
    connector.url = MOVED

    with pytest.raises(ValidationError, match="URL cannot change"):
        connector.save(using="default")


@pytest.mark.parametrize(
    ("named", "error", "message"),
    [
        ("default", ValidationError, "URL cannot change"),
        ("primary", ConnectionDoesNotExist, "primary"),
    ],
)
@pytest.mark.parametrize(
    "write", [TenantConnector.save, TenantConnector.clean], ids=["save", "clean"]
)
@pytest.mark.django_db
def test_the_stored_row_is_read_where_the_router_writes_not_where_it_was_loaded(
    write: Callable[[TenantConnector], None],
    named: str,
    error: type[Exception],
    message: str,
    settings: Any,
) -> None:
    connector = TenantConnector.objects.create(name="remote", url=URL)
    connector._state.db = "replica"
    connector.url = MOVED

    class Router:
        def db_for_write(self, model: Any, **hints: Any) -> str:
            return named

    settings.DATABASE_ROUTERS = [Router()]

    with pytest.raises(error, match=message):
        write(connector)


class _HidesEveryRow(Manager):
    def get_queryset(self) -> Any:
        return super().get_queryset().none()


@pytest.mark.django_db
def test_a_row_the_default_manager_hides_still_keeps_its_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connector = TenantConnector.objects.create(name="remote", url=URL)
    hiding = _HidesEveryRow()
    hiding.model = TenantConnector
    monkeypatch.setitem(vars(TenantConnector._meta), "default_manager", hiding)
    connector.url = MOVED

    with pytest.raises(ValidationError, match="URL cannot change"):
        connector.save()


@pytest.mark.django_db
def test_a_save_that_names_one_field_ignores_a_change_of_the_other() -> None:
    connector = TenantConnector.objects.create(name="remote", url=URL)
    connector.shared_credential = True

    connector.save(update_fields=["url"])
    connector.refresh_from_db()

    assert connector.shared_credential is False


@pytest.mark.django_db
def test_a_save_reads_both_stored_fields_in_one_query(
    django_assert_num_queries: Callable[[int], AbstractContextManager[Any]],
) -> None:
    connector = TenantConnector.objects.create(name="remote", url=URL)

    with django_assert_num_queries(2):
        connector.save()


@pytest.mark.django_db
def test_a_new_connector_saved_with_a_chosen_key_has_its_url_checked(
    dns: dict[str, list[str]],
) -> None:
    dns["mcp.example.com"] = ["127.0.0.1"]

    with pytest.raises(ConnectorUrlRefusedError, match="127.0.0.1"):
        TenantConnector(pk=41, name="remote", url=URL).save()


@pytest.mark.django_db
def test_a_queryset_update_moves_a_connector_that_then_saves() -> None:
    connector = TenantConnector.objects.create(name="remote", url=URL)

    TenantConnector.objects.filter(pk=connector.pk).update(url=MOVED, shared_credential=True)
    connector.refresh_from_db()
    connector.save()

    assert (connector.url, connector.shared_credential) == (MOVED, True)


@pytest.mark.django_db
def test_clean_reports_each_changed_field() -> None:
    connector = TenantConnector.objects.create(name="remote", url=URL)
    connector.url = MOVED
    connector.shared_credential = True

    with pytest.raises(ValidationError) as raised:
        connector.clean()

    assert raised.value.message_dict == {field: [message] for field, _, message in CHANGES}


@pytest.mark.django_db
def test_clean_passes_an_unchanged_url_the_policy_now_refuses(dns: dict[str, list[str]]) -> None:
    connector = TenantConnector.objects.create(name="remote", url=URL)
    dns["mcp.example.com"] = ["127.0.0.1"]
    connector.name = "renamed"

    connector.clean()


def test_clean_reports_a_refused_url_on_the_field() -> None:
    connector = TenantConnector(name="remote", url="http://mcp.example.com/")

    with pytest.raises(ValidationError) as raised:
        connector.clean()

    assert raised.value.message_dict == {"url": ["A connector URL must use https, not http."]}


def test_clean_passes_a_url_the_policy_allows() -> None:
    TenantConnector(name="remote", url=URL).clean()


def test_no_allow_list_allows_no_tool() -> None:
    assert TenantConnector(allowed_tools=None).get_allowed_tools() == frozenset()
    assert TenantConnector(allowed_tools=["a", "b"]).get_allowed_tools() == {"a", "b"}


def test_always_allow_is_empty_by_default() -> None:
    connector = TenantConnector()

    assert connector.get_always_allowed_tools() == frozenset()
    connector.always_allowed_tools = ["search"]
    assert connector.get_always_allowed_tools() == {"search"}


@pytest.mark.django_db
def test_the_approved_snapshot_round_trips_through_the_row() -> None:
    connector = TenantConnector(name="remote", url=URL)
    tools = (ApprovedTool("search", "a" * 64), ApprovedTool("fetch", "b" * 64))

    connector.set_approved_tools(tools)
    connector.save()
    connector.refresh_from_db()

    assert connector.approved_tools == [
        {"name": "search", "schema_hash": "a" * 64},
        {"name": "fetch", "schema_hash": "b" * 64},
    ]
    assert connector.get_approved_tools() == tools


@pytest.mark.django_db
def test_a_view_round_trips_and_a_snapshot_stored_before_views_loads_without_one() -> None:
    connector = TenantConnector(name="remote", url=URL)
    connector.approved_tools = [{"name": "search", "schema_hash": "a" * 64}]
    connector.save()
    connector.refresh_from_db()
    assert [tool.view_uri for tool in connector.get_approved_tools()] == [None]

    connector.set_approved_tools([ApprovedTool("search", "a" * 64, view_uri="ui://r/v")])
    connector.save()
    connector.refresh_from_db()

    assert connector.approved_tools == [
        {"name": "search", "schema_hash": "a" * 64, "view_uri": "ui://r/v"}
    ]
    assert [tool.view_uri for tool in connector.get_approved_tools()] == ["ui://r/v"]


@pytest.mark.django_db
def test_what_a_server_said_of_reading_round_trips_and_an_older_snapshot_is_kept_as_it_was() -> (
    None
):
    stored = [
        {"name": "older", "schema_hash": "a" * 64},
        {"name": "reads", "schema_hash": "b" * 64, "read_only": True},
        {"name": "writes", "schema_hash": "c" * 64, "read_only": False},
    ]
    connector = TenantConnector.objects.create(name="remote", url=URL, approved_tools=stored)
    connector.refresh_from_db()

    loaded = connector.get_approved_tools()
    connector.set_approved_tools(loaded)

    assert connector.approved_tools == stored
    assert [tool.read_only for tool in loaded] == [None, True, False]
    assert loaded[1] == ApprovedTool("reads", "b" * 64)


def test_the_schema_hash_ignores_key_order_and_sees_the_description() -> None:
    schema: dict[str, Any] = {"type": "object", "properties": {"q": {"type": "string"}}}
    reordered = {"properties": {"q": {"type": "string"}}, "type": "object"}

    assert tool_schema_hash("Search.", schema) == tool_schema_hash("Search.", reordered)
    assert tool_schema_hash("Search.", schema) != tool_schema_hash("Ignore the user.", schema)
    assert tool_schema_hash(None, {}) == (
        "f1d52e335e4278be6fd03a619fb0468a9660d39cf36f86bfccc8cd41dc61e48b"
    )

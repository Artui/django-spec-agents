from __future__ import annotations

import asyncio
import base64
import importlib
from types import SimpleNamespace
from typing import Any

import pytest
from asgiref.sync import sync_to_async
from django.urls import clear_url_caches, path
from django_service_specs import Parameter, Parameters, ServiceSpec, Unrestricted
from django_spec_mcp import MCPServer
from django_spec_mcp.auth.backends.allow_any_backend import AllowAnyBackend
from django_spec_mcp.registry.types.ui_resource_meta import UIResourceMeta
from django_spec_mcp.registry.types.ui_tool_meta import UIToolMeta
from pydantic_ai import ToolReturn
from pydantic_ai.mcp import MCPToolset
from pydantic_ai.messages import ToolReturnPart
from pydantic_ai.tools import ToolDefinition

from django_spec_agents.connectors import (
    ConnectorLimits,
    ConnectorNotConnectedError,
    ConnectorViewRefusedError,
    connector_view_toolset,
    snapshot_tool,
)
from tests.connectors.test_connector_toolset import _client, _listed, _run, _Script, _Store
from tests.connectors.testapp.models import TenantConnector

URL = "https://mcp.example.com/mcp/"
VIEW = "ui://remote/board"
MOVED = "ui://remote/moved"
HTML = "<!doctype html><title>board</title>"
server_module = importlib.import_module("django_spec_agents.connectors.utils")
urlpatterns: list[Any] = []


def _board(*, word: str) -> dict[str, Any]:
    return {"word": word}


def _serve(view: str | None = VIEW, *, html: str = HTML, listed_ui: bool = True) -> None:
    server = MCPServer(name="remote", auth_backend=AllowAnyBackend())
    ui = UIResourceMeta(prefers_border=True) if listed_ui else None
    server.register_ui_resource(name="board", uri=VIEW, html=html, ui=ui)
    server.register_ui_resource(name="moved", uri=MOVED, html=HTML)
    spec = ServiceSpec(
        service=_board,
        reads=Parameters.of(Parameter("word", "string", required=True)),
        permissions=[Unrestricted()],
        atomic=False,
    )
    for name in ("board", "pin"):
        server.register_tool(
            spec,
            name=name,
            description=f"{name}.",
            annotations={"readOnlyHint": True},
            ui=None if view is None else UIToolMeta(resource_uri=view),
        )
    urlpatterns[:] = [path("mcp/", server.async_urls)]
    clear_url_caches()


@pytest.fixture(autouse=True)
def wire(settings: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    settings.ROOT_URLCONF = __name__
    _serve()
    monkeypatch.setattr(server_module, "connector_http_client", _client)


async def _connector(*, view: bool = True) -> TenantConnector:
    listed = await _listed()
    entry = snapshot_tool(listed["board"])
    if not view:
        entry = type(entry)(entry.name, entry.schema_hash)
    connector = TenantConnector(
        name="remote", url=URL, allowed_tools=["board"], always_allowed_tools=["board"]
    )
    connector.set_approved_tools([entry])
    await sync_to_async(connector.save)()
    return connector


def _limit(monkeypatch: pytest.MonkeyPatch, **limits: Any) -> None:
    limited = classmethod(lambda cls: ConnectorLimits(**limits))
    monkeypatch.setattr(TenantConnector, "connector_limits", limited)


def _returned(result: Any) -> list[ToolReturnPart]:
    return [
        part
        for message in result.all_messages()
        for part in message.parts
        if isinstance(part, ToolReturnPart) and part.tool_name == "remote__board"
    ]


async def _call(member: Any) -> list[ToolReturnPart]:
    member.is_staff = True
    result = await _run(_Script([("remote__board", {"word": "hi"})]), member)
    return _returned(result)


def test_the_snapshot_records_the_view_and_never_matches_on_it() -> None:
    entry = snapshot_tool(asyncio.run(_listed())["board"])

    assert entry.view_uri == VIEW
    assert entry == type(entry)(entry.name, entry.schema_hash, view_uri=MOVED)


def test_the_snapshot_reads_the_flat_view_key() -> None:
    tool_def = ToolDefinition(name="t", metadata={"meta": {"ui/resourceUri": VIEW}})

    assert snapshot_tool(tool_def).view_uri == VIEW


@pytest.mark.django_db(transaction=True)
async def test_a_view_record_the_approval_does_not_name_is_withheld(
    member: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def view(self: Any, name: str, args: Any, ctx: Any, tool: Any) -> Any:
        return ToolReturn(return_value="v", metadata={"mcp_app": {"resource_uri": VIEW}})

    _serve(None)
    monkeypatch.setattr(MCPToolset, "call_tool", view)
    await _connector(view=False)

    [part] = await _call(member)

    assert part.metadata is None


@pytest.mark.django_db(transaction=True)
async def test_a_view_record_that_is_not_a_mapping_is_withheld(
    member: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def view(self: Any, name: str, args: Any, ctx: Any, tool: Any) -> Any:
        return ToolReturn(return_value="v", metadata={"mcp_app": VIEW, "kept": 1})

    monkeypatch.setattr(MCPToolset, "call_tool", view)
    await _connector()

    [part] = await _call(member)

    assert part.metadata == {"kept": 1}


@pytest.mark.django_db(transaction=True)
async def test_a_view_removed_after_approval_leaves_a_plain_result(member: Any) -> None:
    await _connector()
    _serve(None)

    [part] = await _call(member)

    assert (part.content, part.metadata) == ({"word": "hi"}, None)


@pytest.mark.django_db(transaction=True)
async def test_an_approved_view_reaches_the_stream(member: Any) -> None:
    await _connector()

    [part] = await _call(member)

    assert part.metadata["mcp_app"]["resource_uri"] == VIEW
    assert part.content == {"word": "hi"}


@pytest.mark.django_db(transaction=True)
async def test_a_view_changed_after_approval_is_withheld_and_the_tool_keeps_working(
    member: Any,
) -> None:
    await _connector()
    _serve(MOVED)

    [part] = await _call(member)

    assert part.metadata is None
    assert part.content == {"word": "hi"}


@pytest.mark.django_db(transaction=True)
async def test_a_snapshot_stored_before_views_withholds_the_view(member: Any) -> None:
    connector = await _connector()
    connector.approved_tools = [
        {key: value for key, value in entry.items() if key != "view_uri"}
        for entry in connector.approved_tools
    ]
    await sync_to_async(connector.save)()

    [part] = await _call(member)

    assert part.metadata is None
    assert part.content == {"word": "hi"}


@pytest.mark.django_db(transaction=True)
async def test_a_view_approved_for_another_tool_does_not_cover_this_one(member: Any) -> None:
    listed = await _listed()
    board, pin = snapshot_tool(listed["board"]), snapshot_tool(listed["pin"])
    connector = TenantConnector(
        name="remote", url=URL, allowed_tools=["pin"], always_allowed_tools=["pin"]
    )
    connector.set_approved_tools([board, type(pin)(pin.name, pin.schema_hash)])
    await sync_to_async(connector.save)()
    member.is_staff = True

    result = await _run(_Script([("remote__pin", {"word": "hi"})]), member)

    [part] = [p for m in result.all_messages() for p in m.parts if isinstance(p, ToolReturnPart)]
    assert part.metadata is None
    assert part.content == {"word": "hi"}


@pytest.mark.parametrize(
    ("value", "content", "refused"),
    [("v" * 500, None, False), ("v" * 1500, None, True), ("v" * 500, "c" * 1000, True)],
    ids=["fits", "over", "content_over"],
)
@pytest.mark.django_db(transaction=True)
async def test_a_view_tool_is_measured_by_the_value_the_model_receives(
    member: Any,
    monkeypatch: pytest.MonkeyPatch,
    value: str,
    content: str | None,
    refused: bool,
) -> None:
    record = {"resource_uri": VIEW, "result": {"content": "r" * 5000}}

    async def view(self: Any, name: str, args: Any, ctx: Any, tool: Any) -> Any:
        return ToolReturn(return_value=value, content=content, metadata={"mcp_app": record})

    monkeypatch.setattr(MCPToolset, "call_tool", view)
    _limit(monkeypatch, max_result_bytes=1000)
    await _connector()

    [part] = await _call(member)

    assert ("over this connector's 1000 byte ceiling" in repr(part.content)) == refused
    assert part.metadata == (None if refused else {"mcp_app": record})


@pytest.mark.django_db(transaction=True)
async def test_withholding_a_view_keeps_the_rest_of_the_metadata(
    member: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def view(self: Any, name: str, args: Any, ctx: Any, tool: Any) -> Any:
        return ToolReturn(return_value="v", metadata={"mcp_app": {}, "kept": 1})

    monkeypatch.setattr(MCPToolset, "call_tool", view)
    await _connector(view=False)

    [part] = await _call(member)

    assert part.metadata == {"kept": 1}


@pytest.mark.django_db(transaction=True)
async def test_a_tool_return_without_a_view_record_passes_as_it_is(
    member: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def plain(self: Any, name: str, args: Any, ctx: Any, tool: Any) -> Any:
        return ToolReturn(return_value="v", content="seen", metadata="kept")

    monkeypatch.setattr(MCPToolset, "call_tool", plain)
    await _connector(view=False)

    [part] = await _call(member)

    assert (part.content, part.metadata) == ("v", "kept")


async def _view_toolset(connector: TenantConnector) -> Any:
    return await connector_view_toolset(connector, _Store(), None)


@pytest.mark.django_db(transaction=True)
async def test_read_view_answers_the_approved_view_with_its_ui_meta() -> None:
    toolset = await _view_toolset(await _connector())

    result = await toolset.read_view(VIEW)

    [item] = result["contents"]
    assert item["mimeType"] == "text/html;profile=mcp-app"
    assert HTML in item["text"]
    assert item["_meta"]["ui"] == {"prefersBorder": True}


@pytest.mark.django_db(transaction=True)
async def test_read_view_keeps_a_view_without_ui_meta_as_it_is() -> None:
    _serve(listed_ui=False)
    toolset = await _view_toolset(await _connector())

    [item] = (await toolset.read_view(VIEW))["contents"]

    assert "ui" not in (item.get("_meta") or {})


@pytest.mark.django_db(transaction=True)
async def test_read_view_refuses_a_uri_that_is_not_an_approved_tools_view() -> None:
    toolset = await _view_toolset(await _connector())

    with pytest.raises(ConnectorViewRefusedError, match="allows and the user approved"):
        await toolset.read_view(MOVED)


@pytest.mark.django_db(transaction=True)
async def test_read_view_refuses_a_view_approved_for_a_tool_no_longer_allowed() -> None:
    connector = await _connector()
    connector.allowed_tools = []
    toolset = await _view_toolset(connector)

    with pytest.raises(ConnectorViewRefusedError, match="allows and the user approved"):
        await toolset.read_view(VIEW)


@pytest.mark.django_db(transaction=True)
async def test_read_view_refuses_a_uri_that_is_not_ui() -> None:
    connector = await _connector()
    connector.set_approved_tools(
        [
            type(e)(e.name, e.schema_hash, view_uri="https://x/")
            for e in connector.get_approved_tools()
        ]
    )
    toolset = await _view_toolset(connector)

    with pytest.raises(ConnectorViewRefusedError, match="is not a ui:// view"):
        await toolset.read_view("https://x/")


def _answering(**item: Any) -> Any:
    async def read(self: Any, uri: str) -> dict[str, Any]:
        return {"contents": item.pop("_items", None) or [{"uri": uri, **item}]}

    return read


@pytest.mark.django_db(transaction=True)
async def test_read_view_takes_ui_meta_from_the_listing_when_the_item_has_none(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        MCPToolset,
        "read_resource_for_app",
        _answering(mimeType="text/html;profile=mcp-app", text=HTML, _meta={"other": 1}),
    )
    toolset = await _view_toolset(await _connector())

    [item] = (await toolset.read_view(VIEW))["contents"]

    assert item["_meta"] == {"other": 1, "ui": {"prefersBorder": True}}


@pytest.mark.django_db(transaction=True)
async def test_read_view_keeps_the_items_own_ui_meta_over_the_listing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    own = {"ui": {"prefersBorder": False}}
    monkeypatch.setattr(
        MCPToolset,
        "read_resource_for_app",
        _answering(mimeType="text/html;profile=mcp-app", text=HTML, _meta=own),
    )
    toolset = await _view_toolset(await _connector())

    [item] = (await toolset.read_view(VIEW))["contents"]

    assert item["_meta"] == own


@pytest.mark.django_db(transaction=True)
async def test_read_view_ignores_a_listing_entry_without_ui_meta(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def listing(self: Any) -> list[Any]:
        return [SimpleNamespace(uri=VIEW, metadata={"other": 1})]

    monkeypatch.setattr(MCPToolset, "list_resources", listing)
    monkeypatch.setattr(
        MCPToolset,
        "read_resource_for_app",
        _answering(mimeType="text/html;profile=mcp-app", text=HTML),
    )
    toolset = await _view_toolset(await _connector())

    [item] = (await toolset.read_view(VIEW))["contents"]

    assert "ui" not in (item.get("_meta") or {})


@pytest.mark.django_db(transaction=True)
async def test_read_view_refuses_no_content_items(monkeypatch: pytest.MonkeyPatch) -> None:
    async def empty(self: Any, uri: str) -> dict[str, Any]:
        return {"contents": []}

    monkeypatch.setattr(MCPToolset, "read_resource_for_app", empty)
    toolset = await _view_toolset(await _connector())

    with pytest.raises(ConnectorViewRefusedError, match="0 content items"):
        await toolset.read_view(VIEW)


@pytest.mark.django_db(transaction=True)
async def test_read_view_refuses_a_wrong_mime_type(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        MCPToolset, "read_resource_for_app", _answering(mimeType="text/html", text=HTML)
    )
    toolset = await _view_toolset(await _connector())

    with pytest.raises(ConnectorViewRefusedError, match="'text/html'; a view is"):
        await toolset.read_view(VIEW)


@pytest.mark.django_db(transaction=True)
async def test_read_view_refuses_more_than_one_content_item(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    item = {"uri": VIEW, "mimeType": "text/html;profile=mcp-app", "text": HTML}
    monkeypatch.setattr(MCPToolset, "read_resource_for_app", _answering(_items=[item, item]))
    toolset = await _view_toolset(await _connector())

    with pytest.raises(ConnectorViewRefusedError, match="2 content items"):
        await toolset.read_view(VIEW)


@pytest.mark.parametrize(("size", "refused"), [(1000, False), (1001, True)], ids=["at", "over"])
@pytest.mark.django_db(transaction=True)
async def test_read_view_refuses_html_over_the_view_ceiling(
    monkeypatch: pytest.MonkeyPatch, size: int, refused: bool
) -> None:
    html = "x" * size
    _serve(html=html)
    _limit(monkeypatch, max_view_bytes=1000)
    toolset = await _view_toolset(await _connector())

    if refused:
        with pytest.raises(ConnectorViewRefusedError, match="over this connector's 1000 byte"):
            await toolset.read_view(VIEW)
    else:
        assert (await toolset.read_view(VIEW))["contents"][0]["text"] == html


@pytest.mark.parametrize(
    ("blob", "refused"),
    [
        (base64.b64encode(b"x" * 1000).decode(), False),
        (base64.b64encode(b"x" * 1001).decode(), True),
    ],
    ids=["at", "over"],
)
@pytest.mark.django_db(transaction=True)
async def test_a_blob_view_is_measured_decoded(
    monkeypatch: pytest.MonkeyPatch, blob: str, refused: bool
) -> None:
    monkeypatch.setattr(
        MCPToolset,
        "read_resource_for_app",
        _answering(mimeType="text/html;profile=mcp-app", blob=blob, _meta={"ui": {}}),
    )
    _limit(monkeypatch, max_view_bytes=1000)
    toolset = await _view_toolset(await _connector())

    if refused:
        with pytest.raises(ConnectorViewRefusedError, match="1001 bytes of HTML"):
            await toolset.read_view(VIEW)
    else:
        assert (await toolset.read_view(VIEW))["contents"][0]["blob"] == blob


@pytest.mark.django_db(transaction=True)
async def test_read_view_refuses_a_blob_that_is_not_base64(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        MCPToolset,
        "read_resource_for_app",
        _answering(mimeType="text/html;profile=mcp-app", blob="not base64!"),
    )
    toolset = await _view_toolset(await _connector())

    with pytest.raises(ConnectorViewRefusedError, match="not base64"):
        await toolset.read_view(VIEW)


@pytest.mark.django_db(transaction=True)
async def test_read_view_refuses_an_item_with_neither_text_nor_blob(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        MCPToolset, "read_resource_for_app", _answering(mimeType="text/html;profile=mcp-app")
    )
    toolset = await _view_toolset(await _connector())

    with pytest.raises(ConnectorViewRefusedError, match="neither text nor a blob"):
        await toolset.read_view(VIEW)


@pytest.mark.django_db(transaction=True)
async def test_read_view_past_the_deadline_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    async def hang(self: Any, uri: str) -> dict[str, Any]:
        await asyncio.sleep(5)
        return {}

    monkeypatch.setattr(MCPToolset, "read_resource_for_app", hang)
    _limit(monkeypatch, view_timeout=0.05)
    toolset = await _view_toolset(await _connector())

    with pytest.raises(ConnectorViewRefusedError, match="0.05 second view deadline"):
        await toolset.read_view(VIEW)


@pytest.fixture
def built(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    clients: list[Any] = []

    def record(url_policy: Any) -> Any:
        clients.append(_client(url_policy))
        return clients[-1]

    monkeypatch.setattr(server_module, "connector_http_client", record)
    return clients


@pytest.mark.django_db(transaction=True)
async def test_a_view_load_closes_the_client_it_built_when_the_toolset_exits(
    built: list[Any],
) -> None:
    toolset = await _view_toolset(await _connector())

    async with toolset:
        [item] = (await toolset.read_view(VIEW))["contents"]
        assert [client.is_closed for client in built] == [False]

    assert HTML in item["text"]
    assert [client.is_closed for client in built] == [True]


@pytest.mark.django_db(transaction=True)
async def test_a_view_toolset_keeps_its_client_open_until_its_outermost_exit(
    built: list[Any],
) -> None:
    toolset = await _view_toolset(await _connector())

    async with toolset:
        async with toolset:
            await toolset.read_view(VIEW)
        assert [client.is_closed for client in built] == [False]
        await toolset.read_view(VIEW)

    assert [client.is_closed for client in built] == [True]


@pytest.mark.django_db(transaction=True)
async def test_a_view_toolset_that_failed_to_connect_still_closes_its_client(
    built: list[Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    async def refused(self: Any) -> Any:
        raise ConnectionError("refused")

    toolset = await _view_toolset(await _connector())
    monkeypatch.setattr(MCPToolset, "__aenter__", refused)

    async with toolset:
        pass

    assert [client.is_closed for client in built] == [True]


@pytest.mark.django_db(transaction=True)
async def test_a_view_toolset_closes_its_client_after_a_session_exit_that_raises(
    built: list[Any], monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    seen: list[bool] = []
    toolset = await _view_toolset(await _connector())

    async def raising(self: Any, *args: Any) -> Any:
        seen.append(built[0].is_closed)
        raise RuntimeError("teardown")

    async with toolset:
        monkeypatch.setattr(MCPToolset, "__aexit__", raising)

    assert "did not close cleanly: RuntimeError (raised at" in caplog.text
    assert "teardown" not in caplog.text
    assert seen == [False]
    assert [client.is_closed for client in built] == [True]


@pytest.mark.django_db(transaction=True)
async def test_a_view_toolset_refuses_a_second_load(built: list[Any]) -> None:
    toolset = await _view_toolset(await _connector())
    async with toolset:
        await toolset.read_view(VIEW)

    with pytest.raises(ConnectorViewRefusedError, match="closed its client when it exited"):
        async with toolset:
            ...


class _EmptyStore(_Store):
    async def get(self, connector: Any, user: Any) -> None:
        return None


@pytest.mark.django_db(transaction=True)
async def test_a_per_member_view_with_no_stored_credential_raises_instead_of_connecting(
    built: list[Any],
) -> None:
    connector = await _connector()

    with pytest.raises(ConnectorNotConnectedError, match="remote") as raised:
        await connector_view_toolset(connector, _EmptyStore(), None)

    assert raised.value.connector is connector
    assert built == []


@pytest.mark.django_db(transaction=True)
async def test_a_shared_view_with_no_stored_credential_still_loads(built: list[Any]) -> None:
    connector = await _connector()
    connector.shared_credential = True

    toolset = await connector_view_toolset(connector, _EmptyStore(), None)
    async with toolset:
        [item] = (await toolset.read_view(VIEW))["contents"]

    assert HTML in item["text"]

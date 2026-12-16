from __future__ import annotations

from typing import Any

import pytest
from django.contrib.auth.models import User

from docs.examples.raw_values import INVOICES, OwedToolset, toolset
from tests.spec_tools.test_spec_toolset import _input_schema_of, ctx_for


async def _first(served: Any, **arguments: Any) -> dict[str, Any]:
    page = await served.call_tool("invoices", {"limit": 1} | arguments, ctx_for(User(pk=1)), None)
    return {"row": page["items"][0], "owed": page.get("owed")}


async def test_the_model_gets_what_the_page_shows() -> None:
    row = {"customer": "Blue Harbour", "account": "...3456"}
    read = {**row, "amount": "$12,345.67", "due": "01 Feb 2026"}
    raw = {**row, "amount": "12345.67", "due": "2026-02-01"}

    assert (await _first(toolset))["row"] == read
    assert (await _first(toolset, raw_values=True))["row"] == raw
    described = _input_schema_of(toolset, "invoices")["properties"]["raw_values"]["description"]
    assert described.endswith("Fields it changes: amount (US dollars); due.")


@pytest.mark.parametrize(("raw", "owed"), [(False, "$13,245.67"), (True, "13245.67")])
async def test_the_total_follows_the_rows_in_both_modes(raw: bool, owed: str) -> None:
    served = OwedToolset({"invoices": INVOICES}, docstring_descriptions=True)

    assert (await _first(served, raw_values=raw))["owed"] == owed

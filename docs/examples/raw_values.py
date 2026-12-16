from __future__ import annotations

import datetime
from dataclasses import dataclass
from decimal import Decimal
from typing import Annotated, Any

from django_service_specs import (
    DataclassPresenter,
    FieldMarking,
    OutputPage,
    SelectorKind,
    SelectorSpec,
    Unrestricted,
    ValueFormatter,
)

from django_spec_agents.spec_tools import SpecToolset


# --8<-- [start:spec]
def dollars(value: Any) -> str:
    return f"${Decimal(value):,.2f}"


def day(value: str) -> str:
    return datetime.date.fromisoformat(value).strftime("%d %b %Y")


MONEY = ValueFormatter(dollars, "string", schema={"description": "US dollars"}, raw_on_request=True)
DAY = ValueFormatter(day, "string", raw_on_request=True)
LAST_FOUR = ValueFormatter(lambda value: f"...{value[-4:]}", "string")


@dataclass
class Invoice:
    customer: str
    amount: Annotated[Decimal, FieldMarking(formatter=MONEY)]
    due: Annotated[datetime.date, FieldMarking(formatter=DAY)]
    account: Annotated[str, FieldMarking(formatter=LAST_FOUR)]


def invoices() -> list[Invoice]:
    """List the unpaid invoices."""
    return [
        Invoice("Blue Harbour", Decimal("12345.67"), datetime.date(2026, 2, 1), "00123456"),
        Invoice("Quiet Mills", Decimal("900.00"), datetime.date(2026, 1, 31), "00987654"),
    ]


INVOICES = SelectorSpec(
    kind=SelectorKind.LIST,
    selector=invoices,
    presenter=DataclassPresenter(Invoice),
    permissions=[Unrestricted()],
)
toolset = SpecToolset({"invoices": INVOICES}, docstring_descriptions=True)
# --8<-- [end:spec]


# --8<-- [start:override]
@dataclass(frozen=True)
class OwedPage(OutputPage):
    owed: str = ""

    def envelope(self, rendered: Any) -> dict[str, Any]:
        return {**super().envelope(rendered), "owed": self.owed}


class OwedToolset(SpecToolset):
    def shape_page(self, rows, *, ctx, page, limit, max_page_size):
        shaped = super().shape_page(
            rows, ctx=ctx, page=page, limit=limit, max_page_size=max_page_size
        )
        owed = sum(invoice.amount for invoice in rows)
        return OwedPage(
            items=shaped.items,
            page=shaped.page,
            limit=shaped.limit,
            total=shaped.total,
            owed=str(owed) if self.raw_values_requested() else dollars(owed),
        )


# --8<-- [end:override]

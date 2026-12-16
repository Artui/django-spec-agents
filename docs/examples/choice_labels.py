from __future__ import annotations

# --8<-- [start:spec]
from dataclasses import dataclass

from django.db.models import IntegerChoices
from django_service_specs import (
    DataclassPresenter,
    DataclassValidator,
    Parameter,
    Parameters,
    SelectorKind,
    SelectorSpec,
    ServiceSpec,
    Unrestricted,
)

from django_spec_agents.spec_tools import SpecToolset


class Status(IntegerChoices):
    OPEN = 1, "Open"
    CLOSED = 2, "Closed"


@dataclass
class Ticket:
    id: int
    status: Status


@dataclass
class Move:
    status: Status


def get_ticket(*, pk: int) -> Ticket:
    return Ticket(id=pk, status=Status.CLOSED)


def set_status(*, pk: int, status: Status) -> Ticket:
    return Ticket(id=pk, status=status)


SPECS = {
    "get_ticket": SelectorSpec(
        kind=SelectorKind.RETRIEVE,
        selector=get_ticket,
        reads=Parameters.of(Parameter("pk", "integer", required=True)),
        presenter=DataclassPresenter(Ticket),
        permissions=[Unrestricted()],
    ),
    "set_status": ServiceSpec(
        service=set_status,
        reads=Parameters.of(Parameter("pk", "integer", required=True)),
        validator=DataclassValidator(Move),
        presenter=DataclassPresenter(Ticket),
        permissions=[Unrestricted()],
    ),
}

DESCRIPTIONS = {"get_ticket": "Read a ticket.", "set_status": "Move a ticket to a status."}

without_labels = SpecToolset(SPECS, descriptions=DESCRIPTIONS)
with_labels = SpecToolset(SPECS, descriptions=DESCRIPTIONS).include_return_schemas()
# --8<-- [end:spec]

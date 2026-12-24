from __future__ import annotations

import copy
import pickle
from collections.abc import Callable

import pytest

from django_spec_agents.connectors.connector_not_connected_error import ConnectorNotConnectedError
from tests.connectors.testapp.models import TenantConnector


@pytest.mark.parametrize(
    "carry", [lambda e: pickle.loads(pickle.dumps(e)), copy.copy, copy.deepcopy]
)
@pytest.mark.parametrize(
    ("reason", "message"),
    [
        (None, "Connect team first: no credential is stored for you."),
        ("it expired", "team: it expired."),
    ],
)
def test_a_carried_error_is_whole(
    carry: Callable[[ConnectorNotConnectedError], ConnectorNotConnectedError],
    reason: str | None,
    message: str,
) -> None:
    carried = carry(ConnectorNotConnectedError(TenantConnector(name="team"), reason))

    assert type(carried) is ConnectorNotConnectedError
    assert (str(carried), carried.args) == (message, (message,))
    assert carried.connector.name == "team"

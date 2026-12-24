from __future__ import annotations

import copy
import pickle
from collections.abc import Callable

import pytest

from django_spec_agents.persistence.run_id_reused_error import RunIdReusedError
from django_spec_agents.persistence.run_not_parked_error import RunNotParkedError

_CARRIES = [lambda e: pickle.loads(pickle.dumps(e)), copy.copy, copy.deepcopy]


@pytest.mark.parametrize("carry", _CARRIES)
def test_a_carried_reuse_error_is_whole(
    carry: Callable[[RunIdReusedError], RunIdReusedError],
) -> None:
    carried = carry(RunIdReusedError("Used before.", run_id="r1"))

    assert type(carried) is RunIdReusedError
    assert (str(carried), carried.args) == ("Used before.", ("Used before.",))
    assert carried.run_id == "r1"


@pytest.mark.parametrize("carry", _CARRIES)
def test_a_carried_not_parked_error_is_whole(
    carry: Callable[[RunNotParkedError], RunNotParkedError],
) -> None:
    carried = carry(RunNotParkedError("Not parked.", run_id="r1", active_run_id="r2"))

    assert type(carried) is RunNotParkedError
    assert (str(carried), carried.args) == ("Not parked.", ("Not parked.",))
    assert (carried.run_id, carried.active_run_id) == ("r1", "r2")

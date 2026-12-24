from __future__ import annotations

import copy
import pickle
from collections.abc import Callable

import pytest

from django_spec_agents.work_items.work_refused_error import WorkRefusedError


@pytest.mark.parametrize(
    "carry", [lambda e: pickle.loads(pickle.dumps(e)), copy.copy, copy.deepcopy]
)
def test_a_carried_error_is_whole(carry: Callable[[WorkRefusedError], WorkRefusedError]) -> None:
    carried = carry(WorkRefusedError("chain", "This work names no person it is for."))

    assert type(carried) is WorkRefusedError
    assert str(carried) == "This work names no person it is for."
    assert (carried.refused, carried.reason) == ("chain", "This work names no person it is for.")

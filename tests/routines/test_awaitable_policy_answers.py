from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import pytest

from django_spec_agents.routines import (
    RoutineFiringRefusedError,
    authorize_firing,
    may_write_routine,
)
from tests.named_agents.testapp.models import TeamAgent, TeamPolicy
from tests.routines.conftest import request_as
from tests.routines.sweeping import routine
from tests.routines.testapp.models import OwnRoutinesPolicy, TeamRoutine

pytestmark = pytest.mark.django_db


class _AsyncWrite(OwnRoutinesPolicy):
    async def can_write(self, request: Any, routine: TeamRoutine) -> bool:
        return True


class _AsyncRun(OwnRoutinesPolicy):
    async def can_run(self, chain: Sequence[Any], routine: TeamRoutine) -> bool:
        return True


async def _async_delegate(self: Any, chain: Sequence[Any], agent: Any) -> bool:
    return True


def _never_awaited(recwarn: pytest.WarningsRecorder) -> list[str]:
    return [str(w.message) for w in recwarn if "never awaited" in str(w.message)]


def test_an_awaitable_can_write_admits_no_write(ana: Any, recwarn: pytest.WarningsRecorder) -> None:
    written = routine(ana, None)

    assert may_write_routine(_AsyncWrite(), request_as(ana), written) is False
    assert _never_awaited(recwarn) == []


def test_an_awaitable_can_run_fires_nothing(ana: Any, recwarn: pytest.WarningsRecorder) -> None:
    fired = routine(ana, None)

    with pytest.raises(RoutineFiringRefusedError, match="may no longer run it"):
        authorize_firing(_AsyncRun(), fired)
    assert _never_awaited(recwarn) == []


def test_an_awaitable_can_delegate_fires_nothing(
    triage: TeamAgent,
    ana: Any,
    monkeypatch: pytest.MonkeyPatch,
    recwarn: pytest.WarningsRecorder,
) -> None:
    monkeypatch.setattr(TeamPolicy, "can_delegate", _async_delegate)
    fired = routine(ana, None, agent_id="support", actor="triage")

    with pytest.raises(RoutineFiringRefusedError, match="takes no work from its requester"):
        authorize_firing(OwnRoutinesPolicy(), fired)
    assert _never_awaited(recwarn) == []

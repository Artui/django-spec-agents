from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Any, Generic, Protocol, TypeVar

from django.db import models
from django.http import HttpRequest

RoutineT = TypeVar("RoutineT", bound=models.Model)


class RoutinePolicy(Protocol, Generic[RoutineT]):
    """Who sees which routines, who may write them, and whether one may fire: the consumer's.

    Set `decides_standing_duties = True` on the policy once its `visible` and `can_write` answer
    for standing duties too, the routines with no requester. A policy without it states no rule
    for them: each is then seen and written by its agent's steward alone, whatever the two
    methods answer.
    """

    def visible(self, request: HttpRequest) -> Iterable[RoutineT]:
        """Every routine the caller may see, disabled ones too."""
        ...

    def can_write(self, request: HttpRequest, routine: RoutineT) -> bool:
        """Whether the caller may save `routine`, a new unsaved one or an existing row."""
        ...

    def can_run(self, chain: Sequence[Any], routine: RoutineT) -> bool:
        """Whether `routine` may fire now as the principals of `chain`; asked with no request.

        The named agent's principal comes first and the requester last. A routine with no `actor`
        has its requester alone, and one with no requester the agent's principal alone, which is
        whatever the host's identities return and need not be a user.

        `False` turns the routine off until a person turns it on again. For a temporary no, such as
        a spent budget or a maintenance window, raise `RoutineFiringSkippedError(reason)`: this
        firing is skipped and the routine keeps its schedule.
        """
        ...

    def new_routine(self, request: HttpRequest) -> RoutineT:
        """An unsaved routine carrying the scope (tenant) a create by the caller writes to."""
        ...

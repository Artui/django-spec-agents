from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from django_spec_agents.routines.abstract_routine import AbstractRoutine
from django_spec_agents.routines.types.preapproved_tool import PreapprovedTool
from django_spec_agents.routines.types.routine_draft import RoutineDraft


@dataclass(frozen=True)
class RoutineCard:
    """What a person is asked to approve, as `authoring_toolset` hands it to `card_text`.

    `routine` is the row as it stands: unsaved and holding only whom it runs as for a create,
    the stored one for an update or a pause. `draft` is the cleaned draft the approval writes
    and `grant` its pre-approved tools, each with the `destructive` flag pinned for it; both are
    `None` for a pause, which writes neither. `default_text` is the card shown when there is no
    `card_text`, in English, for a hook that only adds to it.
    """

    operation: Literal["create", "update", "pause"]
    routine: AbstractRoutine
    draft: RoutineDraft | None
    grant: tuple[PreapprovedTool, ...] | None
    default_text: str

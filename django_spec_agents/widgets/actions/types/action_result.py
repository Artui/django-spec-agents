from __future__ import annotations

from dataclasses import dataclass

from django_spec_agents.widgets.actions.types.action_consent import ActionConsent
from django_spec_agents.widgets.actions.types.action_status import ActionStatus


@dataclass(frozen=True)
class ActionResult:
    """A click's status, with the card to show when, and only when, it is `CONSENT`.

    It never holds what the tool answered, nor why it was refused or failed: the audit line
    says why.
    """

    status: ActionStatus
    consent: ActionConsent | None = None

    def __post_init__(self) -> None:
        if (self.status == ActionStatus.CONSENT) != (self.consent is not None):
            raise ValueError("A result holds a card exactly when it asks for consent.")


__all__ = ["ActionResult"]

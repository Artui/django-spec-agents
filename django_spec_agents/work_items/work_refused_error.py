from __future__ import annotations

from typing import Any

from django.core.exceptions import PermissionDenied


class WorkRefusedError(PermissionDenied):
    """Work was not handed to a named agent, or a worker did not run it.

    `refused` names the rule and `reason` says it in words a model can read:

    - `chain`: the chain names someone, and no person is at its end;
    - `max_chain_length`: the chain would hold too many agents;
    - `principal`: the agent, or someone in the chain, may not act now;
    - `agent`: the agent runs another configuration than the one asked for;
    - `can_delegate`: the agent's policy refuses work from this chain;
    - `charter`: the agent was asked to work for no one, and its charter permits no tool;
    - `budget`: the queue enforces budgets, and the item's is zero or less;
    - `dedupe_key`: the key already names work for the same agent and person through another chain;
    - `started`: the item was delivered again, and its run may be alive or waits for an answer.
    """

    def __init__(self, refused: str, reason: str) -> None:
        super().__init__(reason)
        self.refused = refused
        self.reason = reason

    def __reduce__(self) -> tuple[Any, ...]:
        """An exception is rebuilt from `args` alone, which `__init__` refuses."""
        return PermissionDenied.__new__, (type(self), *self.args), self.__dict__

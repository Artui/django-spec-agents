from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, kw_only=True)
class ActionConsent:
    """The call a person is asked to agree to: show all of it.

    `token` names this exact call for this viewer and is not a secret. `prompt` is the
    question to ask, `None` where neither the host nor the tool has one.
    """

    token: str
    tool: str
    arguments: dict[str, Any]
    prompt: str | None = None


__all__ = ["ActionConsent"]

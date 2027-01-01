from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from django.utils.functional import Promise

from django_spec_agents.utils import sync_answer

logger = logging.getLogger(__name__)


def read_shown_name(handle: str, ask: Callable[[], Any]) -> str | None:
    """The name `ask` answers, unless it fails, which is logged, or only repeats the handle."""
    try:
        answer = sync_answer(ask())
        if not isinstance(answer, (str, Promise)):
            raise TypeError("shown_name() must return text, and not be async.")
        name = " ".join(str(answer).split())
    except Exception:
        logger.exception("The name of the agent %r could not be read.", handle)
        return None
    return name if name and name != handle else None


__all__ = ["read_shown_name"]

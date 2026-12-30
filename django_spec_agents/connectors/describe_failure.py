from __future__ import annotations

import os
import traceback


def describe_failure(error: BaseException) -> str:
    """Class names and where raised, only: a message or traceback can quote a URL with a key."""
    names: dict[str, None] = {}
    seen: set[int] = set()
    waiting = [error]
    while waiting:
        current = waiting.pop(0)
        if id(current) in seen:
            continue
        seen.add(id(current))
        names[type(current).__name__] = None
        members = current.exceptions if isinstance(current, BaseExceptionGroup) else ()
        context = None if current.__suppress_context__ else current.__context__
        waiting += [*members, *(e for e in (current.__cause__, context) if e is not None)]
    raised = traceback.extract_tb(error.__traceback__)[-1]
    return f"{', '.join(names)} (raised at {os.path.basename(raised.filename)}:{raised.lineno})"


__all__ = ["describe_failure"]

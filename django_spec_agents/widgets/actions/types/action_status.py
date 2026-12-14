from __future__ import annotations

from enum import StrEnum


class ActionStatus(StrEnum):
    """What became of a click.

    - `ok`: the tool ran. Refresh the widget.
    - `consent`: nothing ran yet. Show the person the card, and send the click again with its
      token if they agree.
    - `refused`: this viewer may not call the tool, or never connected its connector.
    - `unavailable`: the button is bound to nothing, its tool is gone or changed, or comes
      from a capability given as a function, or a shared widget fixes a value that the tool's
      schema does not list.
    - `failed`: the click lacks a value the tool needs, or the call itself failed.
    """

    OK = "ok"
    CONSENT = "consent"
    REFUSED = "refused"
    UNAVAILABLE = "unavailable"
    FAILED = "failed"


__all__ = ["ActionStatus"]

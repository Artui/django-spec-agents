from __future__ import annotations

# Worded as `spec_tools` words it, so a model is taught one sentence for a missing operation
# whichever route (the in-process specs, the `[mcp]` bridge, a connector) left it out.
UNAVAILABLE_INSTRUCTION = (
    "- These operations exist but cannot be performed right now, so they are not among your "
    "tools. If the user asks for one, say it is unavailable at the moment and give the reason "
    "listed for it, rather than guessing why:"
)

__all__ = ["UNAVAILABLE_INSTRUCTION"]

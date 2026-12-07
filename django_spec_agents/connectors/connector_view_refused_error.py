from __future__ import annotations


class ConnectorViewRefusedError(Exception):
    """`read_view` or `call_tool_for_view` refused a view's request; the message names the rule."""

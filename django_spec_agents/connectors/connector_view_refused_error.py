from __future__ import annotations


class ConnectorViewRefusedError(Exception):
    """`ConnectorToolset.read_view` refused a view; the message names the rule or limit it broke."""

from __future__ import annotations

import re

from django_spec_agents.connectors.abstract_connector import AbstractConnector


def connector_prefix(connector: AbstractConnector, taken: set[str]) -> str:
    """The connector's tool-name prefix, with `_<pk>` added while `taken` holds it."""
    prefix = re.sub(r"[^a-z0-9]+", "_", connector.name.lower())[:24].strip("_") or "connector"
    while prefix in taken:
        prefix = f"{prefix}_{connector.pk}"
    return prefix

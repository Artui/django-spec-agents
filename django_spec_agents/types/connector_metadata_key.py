from __future__ import annotations

# On a connector tool's `ToolDefinition.metadata`: `{"id", "prefix", "host"}` of its connector.
# Hosts hold it: the recipe on the Connectors page tells connector tools apart by it.
CONNECTOR_METADATA_KEY = "django_spec_agents.connector"

__all__ = ["CONNECTOR_METADATA_KEY"]

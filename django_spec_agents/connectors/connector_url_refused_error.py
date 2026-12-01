from __future__ import annotations


class ConnectorUrlRefusedError(ValueError):
    """A connector URL, or an address its host resolves to, that the `UrlPolicy` refuses."""

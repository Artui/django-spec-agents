"""``x-hidden``: a property a readable view leaves out, stamped on that property.

Set with ``Field(json_schema_extra={"x-hidden": True})``; a raw view still shows it.
"""

from __future__ import annotations

X_HIDDEN_KEY = "x-hidden"

__all__ = ["X_HIDDEN_KEY"]

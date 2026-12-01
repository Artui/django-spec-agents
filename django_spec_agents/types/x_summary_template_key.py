"""``x-summary-template``: a label with ``{name}`` placeholders, stamped at the schema root.

A client fills each placeholder from the call's top-level argument of that name and
keeps ``x-summary`` when it cannot.
"""

from __future__ import annotations

X_SUMMARY_TEMPLATE_KEY = "x-summary-template"

__all__ = ["X_SUMMARY_TEMPLATE_KEY"]

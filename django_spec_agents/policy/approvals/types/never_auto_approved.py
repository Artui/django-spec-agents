from __future__ import annotations

NEVER_AUTO_APPROVED: frozenset[str] = frozenset(
    {
        "create_routine",
        "update_routine",
        "pause_routine",
        "create_skill",
        "update_skill",
        "disable_skill",
        "enable_skill",
        "update_widget",
    }
)
"""Tools neither ``GrantedApprovals`` nor ``ReviewedApprovals`` approves, under a name list,
``'all'`` or a grant, so only a person answers them: their approval card is the grant itself, or,
for django-ag-ui's ``update_widget``, the call replaces a saved widget for good."""


__all__ = ["NEVER_AUTO_APPROVED"]

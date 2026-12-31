from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from django_spec_agents.persistence.types.thread_ref import ThreadRef


@dataclass(frozen=True)
class ChildLineageRecord:
    """What a child thread keeps of its lineage, so a later run of it rebuilds the same bounds.

    ``root`` and ``depth`` place it in its tree; ``tools`` and ``gated`` are its parent's
    tools and the ones the parent gated, as sorted lists so the record crosses a queue.
    ``tools`` is ``None`` for work handed to a named agent, which its own mount bounds.
    ``chain`` is whom the thread's runs act as, as ``(kind, identifier)`` pairs with the acting
    agent first and the person it works for last; empty for a child that runs as its user alone.
    ``budget`` is what all runs of a work item's thread may spend together, in dollars, as text for
    the same reason; ``None`` unless its queue enforces budgets.
    """

    root: ThreadRef
    depth: int
    tools: list[str] | None
    gated: list[str] = field(default_factory=list)
    chain: list[list[str]] = field(default_factory=list)
    budget: str | None = None

    def to_json(self) -> dict[str, Any]:
        """The record as the JSON a store keeps; ``chain`` and ``budget`` only when set."""
        kept: dict[str, Any] = {
            "root": {"thread_id": self.root.thread_id, "scope": self.root.scope},
            "depth": self.depth,
            "tools": None if self.tools is None else list(self.tools),
            "gated": list(self.gated),
        }
        if self.chain:
            kept["chain"] = [list(pair) for pair in self.chain]
        if self.budget is not None:
            kept["budget"] = self.budget
        return kept

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> ChildLineageRecord:
        """The record a store kept with ``to_json``."""
        root = data["root"]
        return cls(
            root=ThreadRef(root["thread_id"], root["scope"]),
            depth=data["depth"],
            tools=None if data["tools"] is None else list(data["tools"]),
            gated=list(data["gated"]),
            chain=[list(pair) for pair in data.get("chain", ())],
            budget=data.get("budget"),
        )


__all__ = ["ChildLineageRecord"]

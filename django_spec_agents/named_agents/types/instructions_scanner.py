from __future__ import annotations

from typing import Protocol

from django_spec_agents.named_agents.types.instructions_scan_result import InstructionsScanResult


class InstructionsScanner(Protocol):
    """Scans an agent's instructions: a skill policy's scanner, or the harness's, is one."""

    def scan(self, content: str, *, source: str = "") -> InstructionsScanResult:
        """Scan `content`; `source` labels it, as `agent:<handle>:instructions`. Not async."""
        ...


__all__ = ["InstructionsScanner"]

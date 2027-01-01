from __future__ import annotations

from typing import Protocol, runtime_checkable

from django_spec_agents.named_agents.types.instructions_scanner import InstructionsScanner


@runtime_checkable
class NamedAgentScanning(Protocol):
    """The optional hook a [`NamedAgentPolicy`][django_spec_agents.named_agents.NamedAgentPolicy]
    adds to scan an agent's instructions, with the scanner a skill policy takes.

    Each run of a named agent scans its instructions first, and leaves out text the scanner flags.
    `scan` is given the source `agent:<handle>:instructions`. A policy without `scanner`, or whose
    `scanner` is `None`, scans nothing. An async `scan` is refused with `ImproperlyConfigured`.
    """

    scanner: InstructionsScanner | None


__all__ = ["NamedAgentScanning"]

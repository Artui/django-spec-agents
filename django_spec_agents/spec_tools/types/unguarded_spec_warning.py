from __future__ import annotations


class UnguardedSpecWarning(UserWarning):
    """A spec was exposed as a tool with no ``permissions``."""

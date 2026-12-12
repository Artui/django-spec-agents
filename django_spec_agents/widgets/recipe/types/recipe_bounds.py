from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, kw_only=True)
class RecipeBounds:
    """What one evaluation may cost; breaching a bound fails the path.

    `results_bytes` caps every call's result together, as JSON. The rest are per path:
    `cpu_seconds` of this thread's CPU time, `depth` of nested evaluation and of the
    result, `items` in any list, `value_size` of any intermediate value (its nodes and
    characters), and `output_bytes` of the result as JSON.
    """

    results_bytes: int = 1_000_000
    cpu_seconds: float = 2.0
    depth: int = 200
    items: int = 10_000
    value_size: int = 4_000_000
    output_bytes: int = 64 * 1024

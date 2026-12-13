from __future__ import annotations

import math
from typing import Any


def same_value(left: Any, right: Any) -> bool:
    """Whether two JSON values are equal: `8` is `8.0`, but `true` is not `1`.

    Floats may differ in their last digits, which depend on how a runtime adds them up.
    """
    if isinstance(left, dict) and isinstance(right, dict):
        return left.keys() == right.keys() and all(
            same_value(value, right[key]) for key, value in left.items()
        )
    if isinstance(left, list) and isinstance(right, list):
        return len(left) == len(right) and all(map(same_value, left, right))
    if isinstance(left, bool) or isinstance(right, bool):
        return left is right
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        return left == right or _is_close(left, right)
    return left == right


def _is_close(left: float, right: float) -> bool:
    """Whether two unequal numbers differ by rounding alone, which two whole ones never do."""
    try:
        if float(left).is_integer() and float(right).is_integer():
            return False
        return math.isclose(left, right, rel_tol=1e-12)
    except OverflowError:
        return False

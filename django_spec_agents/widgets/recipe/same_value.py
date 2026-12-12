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
        # Two whole numbers, an id say, are compared exactly.
        whole = float(left).is_integer() and float(right).is_integer()
        return left == right or (not whole and math.isclose(left, right, rel_tol=1e-12))
    return left == right

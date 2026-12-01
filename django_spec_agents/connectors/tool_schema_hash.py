from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from typing import Any


def tool_schema_hash(description: str | None, input_schema: Mapping[str, Any]) -> str:
    """A stable SHA-256 of a tool's description and input schema, the snapshot's unit."""
    canonical = json.dumps(
        {"description": description, "input_schema": input_schema},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(canonical.encode()).hexdigest()

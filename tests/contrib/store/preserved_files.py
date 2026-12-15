from __future__ import annotations

from typing import Any

from pydantic_ai import BinaryContent
from pydantic_ai.messages import FilePart, ModelRequest, ModelResponse, TextPart, UserPromptPart
from pydantic_ai.ui.ag_ui import AGUIAdapter

PNG = BinaryContent(b"\x89PNG" * 512, media_type="image/png")


def preserved_thread(file: BinaryContent = PNG) -> list[dict[str, Any]]:
    """A thread as the AG-UI adapter dumps it with ``preserve_file_data``: a file mid-reply."""
    history = [
        ModelRequest(parts=[UserPromptPart("draw it")]),
        ModelResponse(parts=[TextPart("here"), FilePart(file), TextPart("done")]),
    ]
    dumped = AGUIAdapter.dump_messages(history, preserve_file_data=True)
    return [m.model_dump(mode="json", by_alias=True, exclude_none=True) for m in dumped]

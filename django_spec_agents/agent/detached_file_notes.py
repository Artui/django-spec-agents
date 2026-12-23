from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace
from itertools import groupby
from typing import Any

from pydantic_ai import RunContext
from pydantic_ai.capabilities import AbstractCapability, CapabilityOrdering
from pydantic_ai.messages import (
    BinaryContent,
    ModelMessage,
    ModelRequest,
    ModelRequestPart,
    ToolCallPart,
    ToolReturnPart,
)
from pydantic_ai.models import ModelRequestContext
from pydantic_ai.tools import ToolDefinition

from django_spec_agents.agent.types.file_note import FileNote
from django_spec_agents.agent.utils import FILE_ID_KEY, detached_file_note, read_file_note


class DetachedFileNotes(AbstractCapability[Any]):
    """Tells the model when a file that a tool attached is not in the request any more.

    ``read_attachment`` and a spec tool that returns a file answer with a note, and the file goes
    to the model beside it. A later run may have the note alone, as when its history is what a
    client posted. In each model request, a note whose own file is missing becomes "[name] is no
    longer attached." and how to get it back: call ``read_attachment`` with the id, call a
    selector's tool again, or, for a service, say so, since calling it repeats what it does.
    A note whose file is there is left as it is.

    Only the request changes: the run's messages, and whatever stores them, keep the note. The
    notes written before 0.59.0 are recognised too. One of a spec tool does not say what kind of
    tool it was, so it suggests a call only when the request offers that tool as read-only.

    [`build_agent`][django_spec_agents.build_agent] always composes it. Add it to the
    ``capabilities`` of an ``Agent`` you construct yourself.
    """

    def get_ordering(self) -> CapabilityOrdering:
        """Innermost, so no compaction stores its rewrite. Its place among others there varies."""
        return CapabilityOrdering(position="innermost")

    async def before_model_request(
        self, ctx: RunContext[Any], request_context: ModelRequestContext
    ) -> ModelRequestContext:
        """The request with each note whose file it lacks rewritten, on copies."""
        offered = request_context.model_request_parameters.function_tools
        read_only = {tool.name for tool in offered if _is_read_only(tool)}
        request_context.messages = _with_detached_notes(request_context.messages, read_only)
        return request_context


def _is_read_only(tool: ToolDefinition) -> bool:
    annotations = (tool.metadata or {}).get("annotations")
    return isinstance(annotations, Mapping) and annotations.get("readOnlyHint") is True


def _with_detached_notes(messages: list[ModelMessage], read_only: set[str]) -> list[ModelMessage]:
    """``messages`` with the notes rewritten; a file is looked for up to the next response."""
    rebuilt: list[ModelMessage] = []
    calls: dict[str, ToolCallPart] = {}
    for is_request, group in groupby(messages, key=lambda m: isinstance(m, ModelRequest)):
        run = list(group)
        parts = [part for message in run for part in message.parts]
        if not is_request:
            calls.update({p.tool_call_id: p for p in parts if isinstance(p, ToolCallPart)})
            rebuilt += run
            continue
        texts = _detached(parts, calls, read_only)
        rebuilt += [_rewritten(message, texts) for message in run] if texts else run
    return rebuilt


def _rewritten(message: Any, texts: dict[int, str]) -> Any:
    if not any(id(part) in texts for part in message.parts):
        return message
    parts = [
        replace(part, content=texts[id(part)]) if id(part) in texts else part
        for part in message.parts
    ]
    return replace(message, parts=parts)


def _detached(
    parts: Sequence[Any], calls: dict[str, ToolCallPart], read_only: set[str]
) -> dict[int, str]:
    """The new text of each part whose note's file is not among ``parts``, by the part's id."""
    notes = [
        (part, note)
        for part in parts
        if isinstance(part, ToolReturnPart)
        and isinstance(part.content, str)
        and (note := read_file_note(part.content)) is not None
    ]
    if not notes:
        return {}
    files = {file.identifier: file for part in parts for file in _files(part)}
    claimed = {_file_id(part) for part, _ in notes}
    unclaimed = {
        (file.media_type, len(file.data)) for key, file in files.items() if key not in claimed
    }
    return {
        id(part): _way_back(part, note, calls.get(part.tool_call_id), read_only)
        for part, note in notes
        if not (
            (note.mime, note.size) in unclaimed
            if _file_id(part) is None
            else _file_id(part) in files
        )
    }


def _file_id(part: ToolReturnPart) -> str | None:
    """The file's id, which a result keeps in a snapshot and loses through a client."""
    found = part.metadata.get(FILE_ID_KEY) if isinstance(part.metadata, dict) else None
    return found if isinstance(found, str) else None


def _files(part: ModelRequestPart) -> list[BinaryContent]:
    """The files sent beside the results, whichever part type carries them."""
    content = getattr(part, "content", None)
    if isinstance(part, ToolReturnPart) or not isinstance(content, list | tuple):
        return []
    return [item for item in content if isinstance(item, BinaryContent)]


def _way_back(
    part: ToolReturnPart, note: FileNote, call: ToolCallPart | None, read_only: set[str]
) -> str:
    if note.again is None and part.tool_name in read_only:
        note = replace(note, again="arguments", tool=part.tool_name)
    elif note.tool is not None and part.tool_name.endswith(f"_{note.tool}"):
        note = replace(note, tool=part.tool_name)
    given = None if call is None else call.args_as_dict().get("attachment_id")
    return detached_file_note(note, attachment_id=given if isinstance(given, str) else None)


__all__ = ["DetachedFileNotes"]

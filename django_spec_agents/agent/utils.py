from __future__ import annotations

import re

from pydantic_ai.messages import BinaryContent, ToolReturn

from django_spec_agents.agent.types.file_note import FileNote

# Non-``text/*`` content types whose bytes are still UTF-8 text worth inlining.
_TEXTUAL_MIMES = frozenset(
    {
        "application/json",
        "application/xml",
        "application/javascript",
        "application/x-yaml",
        "image/svg+xml",
    }
)


def is_textual(mime: str) -> bool:
    """Whether ``mime`` names a type whose bytes are read as UTF-8 text."""
    return mime.startswith("text/") or mime in _TEXTUAL_MIMES


def as_text(content: bytes, mime: str) -> str | None:
    """UTF-8 text for a textual content type, or ``None`` when binary/undecodable."""
    if not is_textual(mime):
        return None
    try:
        return content.decode("utf-8")
    except UnicodeDecodeError:
        return None


def over_limit_note(name: str, mime: str, size: str, max_bytes: int, *, text: bool) -> str:
    """The note for a file over ``max_bytes``: described rather than read, or attached."""
    if text:
        return (
            f"[{name}] is a {mime} file ({size}), over the {max_bytes}-byte limit for "
            "returning a file's contents; it was described rather than read."
        )
    return (
        f"[{name}] is a {mime} file ({size}), over the {max_bytes}-byte limit for "
        "attaching a file's contents; it was described rather than attached."
    )


def unread_note(name: str, mime: str, size: str) -> str:
    """The note for a file that is neither text nor a type the model reads."""
    return f"[{name}] is a {mime or 'binary'} file ({size}); its content is not text and was not inlined."  # noqa: E501


# On the ``metadata`` of an attached file's result: the ``identifier`` of its ``BinaryContent``.
FILE_ID_KEY = "attached_file"

# The two wordings of an attached file's note, after its name, type and size: the one
# written now, and the one stored before 0.59.0.
_WERE_ATTACHED = (
    "its contents were attached when this tool ran. A later run, such as one that continues "
    "after an approval or an answer, may not have them. If you cannot see them now, "
)
_FOR_THIS_TURN = "its contents are attached to this tool result, for this turn."
_FOR_THIS_TURN_BY_ID = " Call read_attachment again with the same id if a later turn needs them."

# How to get the file back, which ends the note written now.
READ_AGAIN = "call read_attachment again with the same id before using them."


def call_again(tool: str | None) -> str:
    """The way back to a file from a tool that is free to call again; ``None`` names no tool."""
    if tool is None:
        return "repeat the call that returned it, with the same arguments, before using them."
    return f"call {tool} again with the same arguments before using them."


def calling_repeats(tool: str | None) -> str:
    """The way back from a tool whose every call repeats what it does; ``None`` names no tool."""
    calling = "making the call that returned it" if tool is None else f"calling {tool}"
    return f"say so instead of guessing; {calling} again repeats what it does."


_TOOL = "TOOL"
# A longer text is no note, and backtracking over it would hold the event loop.
_LONGEST_NOTE = 4096
_FILE_NOTE = re.compile(
    r"\[(?P<name>.*)\] is a (?P<mime>.+) file \((?P<size>[0-9]{1,19}) bytes\); (?:"
    + re.escape(_WERE_ATTACHED)
    + f"(?:(?P<id>{re.escape(READ_AGAIN)})"
    + "|"
    + re.escape(call_again(_TOOL)).replace(_TOOL, r"(?P<arguments>\S+)")
    + f"|(?P<arguments_unnamed>{re.escape(call_again(None))})"
    + "|"
    + re.escape(calling_repeats(_TOOL)).replace(_TOOL, r"(?P<repeats>\S+)")
    + f"|(?P<repeats_unnamed>{re.escape(calling_repeats(None))})"
    + f")|{re.escape(_FOR_THIS_TURN)}(?P<old_id>{re.escape(_FOR_THIS_TURN_BY_ID)})?)",
    re.DOTALL,
)


def attached_file(data: bytes, *, name: str, mime: str, again: str) -> ToolReturn:
    """``data`` attached as file content; ``again`` is how to get it back in a later run."""
    file = BinaryContent(data=data, media_type=mime)
    return ToolReturn(
        return_value=f"[{name}] is a {mime} file ({len(data)} bytes); {_WERE_ATTACHED}{again}",
        content=[file],
        metadata={FILE_ID_KEY: file.identifier},
    )


def read_file_note(text: str) -> FileNote | None:
    """``text`` as the note ``attached_file`` writes, or wrote, when the whole of it is one."""
    match = _FILE_NOTE.fullmatch(text) if len(text) <= _LONGEST_NOTE else None
    if match is None:
        return None
    name, mime, size = match["name"], match["mime"], int(match["size"])
    if match["id"] or match["old_id"]:
        return FileNote(name, mime, size, "id")
    if match["arguments"] or match["arguments_unnamed"]:
        return FileNote(name, mime, size, "arguments", match["arguments"])
    if match["repeats"] or match["repeats_unnamed"]:
        return FileNote(name, mime, size, "repeats", match["repeats"])
    return FileNote(name, mime, size, None)


def detached_file_note(note: FileNote, *, attachment_id: str | None = None) -> str:
    """What the model reads in place of ``note`` once its file is not in the request."""
    if note.again == "id":
        which = "" if attachment_id is None else f" ({attachment_id!r})"
        again = f"Call read_attachment again with the same id{which} before using its contents."
    elif note.again == "arguments":
        call = (
            "Repeat the call that returned it, with the same arguments,"
            if note.tool is None
            else f"Call {note.tool} again with the same arguments"
        )
        again = f"{call} before using its contents."
    elif note.again == "repeats":
        again = f"S{calling_repeats(note.tool)[1:]}"
    else:
        again = "Say so instead of guessing at its contents."
    return f"[{note.name}] is no longer attached. {again}"

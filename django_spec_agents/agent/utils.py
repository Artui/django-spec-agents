from __future__ import annotations

from pydantic_ai.messages import BinaryContent, ToolReturn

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


def attached_file(data: bytes, *, name: str, mime: str, again: str) -> ToolReturn:
    """``data`` attached as file content; ``again`` is how to get it back in a later run."""
    return ToolReturn(
        return_value=(
            f"[{name}] is a {mime} file ({len(data)} bytes); its contents were attached "
            "when this tool ran. A later run, such as one that continues after an approval "
            f"or an answer, may not have them. If you cannot see them now, {again}"
        ),
        content=[BinaryContent(data=data, media_type=mime)],
    )

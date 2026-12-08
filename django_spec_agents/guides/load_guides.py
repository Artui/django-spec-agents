from __future__ import annotations

from pathlib import Path

from django_spec_agents.guides.invalid_guide_error import InvalidGuideError
from django_spec_agents.guides.parse_guide_md import parse_guide_md
from django_spec_agents.guides.types.guide import Guide


def load_guides(directory: Path | str) -> tuple[Guide, ...]:
    """The guides in `directory`, one `<name>/SKILL.md` each, in name order.

    A missing directory holds no guides.

    Raises:
        InvalidGuideError: a `SKILL.md` that does not parse, naming its path, or a guide
            whose `name` is not its directory's.
    """
    guides: list[Guide] = []
    for path in sorted(Path(directory).glob("*/SKILL.md")):
        try:
            guide = parse_guide_md(path.read_text(encoding="utf-8"))
        except InvalidGuideError as error:
            raise InvalidGuideError(f"{path}: {error}") from error
        if guide.name != path.parent.name:
            raise InvalidGuideError(
                f"{path}: the guide is named {guide.name!r}, not its directory."
            )
        guides.append(guide)
    return tuple(guides)

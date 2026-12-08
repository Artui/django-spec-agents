from __future__ import annotations

from django_spec_agents.guides.invalid_guide_error import InvalidGuideError
from django_spec_agents.guides.types.guide import Guide
from django_spec_agents.skills.invalid_skill_error import InvalidSkillError
from django_spec_agents.skills.types.skill_draft import SkillDraft
from django_spec_agents.skills.utils import clean_draft, read_flag, read_scalar, split_frontmatter

_FIELDS = frozenset({"name", "description", "license", "compatibility", "metadata"})
_REFUSED = frozenset({"when_to_use", "allowed-tools", "user-invocable", "disable-model-invocation"})
_PREFIX = "django-spec-agents."
_ROUTES = f"{_PREFIX}routes"
_TOOLS = f"{_PREFIX}tools"
_AUTO_LOAD = f"{_PREFIX}auto-load"
_KEYS = frozenset({_ROUTES, _TOOLS, _AUTO_LOAD})
_ONE_LINE = (
    "Guide metadata {!r} is not read: lists and nested maps are not read, and a value is one "
    "line, space-separated where it is a list."
)


def _entries(lines: list[str]) -> tuple[dict[str, str], dict[str, str]]:
    """The top-level `key: value` pairs and the one-level `metadata` block's, unread."""
    fields: dict[str, str] = {}
    metadata: dict[str, str] = {}
    in_metadata = False
    depth: int | None = None
    for line in lines:
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, separator, raw = line.strip().partition(":")
        nested = line[0].isspace()
        if nested and in_metadata and (key.startswith("-") or raw.strip()[:1] in ("[", "{")):
            raise InvalidGuideError(_ONE_LINE.format(line.strip()))
        if not separator or (nested and not in_metadata):
            raise InvalidGuideError(
                "A guide's frontmatter reads one-line `key: value` entries, nested under "
                "`metadata` only."
            )
        if nested:
            indent = len(line) - len(line.lstrip())
            depth = indent if depth is None else depth
            if indent > depth or not raw.strip():
                raise InvalidGuideError(_ONE_LINE.format(line.strip()))
            if indent < depth:
                raise InvalidGuideError("Guide metadata entries share one indentation.")
        if nested and key.startswith(_PREFIX) and key not in _KEYS:
            raise InvalidGuideError(f"Guide metadata key {key!r} is not supported.")
        if not nested and key in _REFUSED:
            raise InvalidGuideError(
                f"A guide refuses {key!r}: its trigger goes in `description`, and it grants "
                "nothing."
            )
        if not nested and key not in _FIELDS:
            raise InvalidGuideError(f"Guide frontmatter field {key!r} is not supported.")
        if not nested:
            in_metadata = key == "metadata"
        target = metadata if nested else fields
        if key in target:
            raise InvalidGuideError(f"The guide's frontmatter repeats {key!r}.")
        target[key] = raw.strip()
    return fields, metadata


def parse_guide_md(text: str) -> Guide:
    """Read a guide's `SKILL.md` into a `Guide`.

    It reads `name`, `description`, `license`, `compatibility` and, under `metadata`, the
    space-separated `django-spec-agents.routes` and `django-spec-agents.tools` and the
    `django-spec-agents.auto-load` flag. Every other metadata key is the host's, kept in
    `Guide.metadata`, unless it starts with `django-spec-agents.`. A metadata value is one line:
    lists and nested maps are refused. A `SKILL.md` with no such metadata reads as a guide offered
    everywhere. `parse_skill_md` stays strict and refuses `metadata`.

    Raises:
        InvalidGuideError: a field it refuses (`when_to_use`, `allowed-tools`,
            `user-invocable`, `disable-model-invocation`) or cannot read losslessly,
            `auto-load` without routes, or a broken name, description or body.
    """
    try:
        lines, body = split_frontmatter(text)
        fields, metadata = _entries(lines)
        values = {key: read_scalar(key, raw) for key, raw in fields.items() if key != "metadata"}
        meta = {key: read_scalar(key, raw) for key, raw in metadata.items()}
        if fields.get("metadata"):
            raise InvalidGuideError("A guide's `metadata` is a block of indented entries.")
        for required in ("name", "description"):
            if required not in values:
                raise InvalidGuideError(f"The guide's frontmatter has no {required!r}.")
        draft = clean_draft(SkillDraft(values["name"], values["description"], body))
        auto_load = read_flag(_AUTO_LOAD, metadata.get(_AUTO_LOAD, "false"))
    except InvalidSkillError as error:
        raise InvalidGuideError(str(error)) from error
    return Guide(
        name=draft.name,
        description=draft.description,
        body=draft.body,
        routes=tuple(meta.get(_ROUTES, "").split()),
        tools=tuple(meta.get(_TOOLS, "").split()),
        auto_load=auto_load,
        metadata=tuple((key, value) for key, value in meta.items() if not key.startswith(_PREFIX)),
    )

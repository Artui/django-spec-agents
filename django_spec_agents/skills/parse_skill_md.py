from __future__ import annotations

from django_spec_agents.skills.invalid_skill_error import InvalidSkillError
from django_spec_agents.skills.types.skill_draft import SkillDraft
from django_spec_agents.skills.utils import clean_draft, read_flag, read_scalar, split_frontmatter

_FIELDS = frozenset({"name", "description", "user-invocable", "disable-model-invocation"})
_DRAFT_FIELD = {
    "name": "name",
    "description": "description",
    "user-invocable": "user_invocable",
    "disable-model-invocation": "model_invocable",
}


def _frontmatter(lines: list[str]) -> dict[str, str]:
    """The raw `key: value` pairs between the delimiters; one-line entries only."""
    fields: dict[str, str] = {}
    for line in lines:
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, separator, raw = line.partition(":")
        if line[0].isspace() or not separator:
            raise InvalidSkillError(
                "SKILL.md import reads one-line `key: value` frontmatter entries only."
            )
        if key not in _FIELDS:
            raise InvalidSkillError(f"SKILL.md frontmatter field {key!r} is not supported.")
        if key in fields:
            raise InvalidSkillError(
                f"SKILL.md frontmatter repeats {key!r}.", field=_DRAFT_FIELD[key]
            )
        fields[key] = raw.strip()
    return fields


def parse_skill_md(text: str) -> SkillDraft:
    """Read a `SKILL.md` into a cleaned `SkillDraft`; raises `InvalidSkillError` if it cannot.

    The frontmatter is a strict subset of YAML: one-line entries for `name`, `description`,
    `user-invocable` and `disable-model-invocation`, and nothing else, so no field is dropped.
    """
    lines, body = split_frontmatter(text)
    fields = _frontmatter(lines)
    for required in ("name", "description"):
        if required not in fields:
            raise InvalidSkillError(
                f"The SKILL.md frontmatter has no {required!r}.", field=required
            )
    return clean_draft(
        SkillDraft(
            name=read_scalar("name", fields["name"], field="name"),
            description=read_scalar("description", fields["description"], field="description"),
            body=body,
            user_invocable=read_flag(
                "user-invocable", fields.get("user-invocable", "true"), field="user_invocable"
            ),
            model_invocable=not read_flag(
                "disable-model-invocation",
                fields.get("disable-model-invocation", "false"),
                field="model_invocable",
            ),
        )
    )

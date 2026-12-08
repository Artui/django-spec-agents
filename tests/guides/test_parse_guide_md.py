from __future__ import annotations

import pytest

from django_spec_agents.guides import Guide, InvalidGuideError, parse_guide_md
from django_spec_agents.skills import InvalidSkillError, parse_skill_md

GUIDE = """---
name: move-slot
description: "Use when moving a slot: week first."
# A comment line.
license: MIT
compatibility: django-spec-agents
metadata:
  author: ops
  django-spec-agents.routes: "agenda *.week"
  django-spec-agents.tools: navigate_to_route move_slot
  django-spec-agents.auto-load: "true"
---

Open the week view first.

"""


def test_parse_reads_the_guide_metadata() -> None:
    assert parse_guide_md(GUIDE) == Guide(
        name="move-slot",
        description="Use when moving a slot: week first.",
        body="Open the week view first.",
        routes=("agenda", "*.week"),
        tools=("navigate_to_route", "move_slot"),
        auto_load=True,
        metadata=(("author", "ops"),),
    )


def test_a_skill_md_with_no_guide_metadata_loads_unchanged() -> None:
    text = (
        "---\nname: triage\ndescription: 'Use to triage: sort first.'\n---\n\nSort.\n\nThen act.\n"
    )
    skill = parse_skill_md(text)

    guide = parse_guide_md(text)

    assert (guide.name, guide.description, guide.body) == (
        skill.name,
        skill.description,
        skill.body,
    )
    assert (guide.routes, guide.tools, guide.auto_load) == ((), (), False)


def test_parse_skill_md_still_refuses_a_guides_metadata() -> None:
    with pytest.raises(InvalidSkillError, match="'metadata' is not supported"):
        parse_skill_md("---\nname: x\ndescription: d\nmetadata:\n  a: b\n---\nb\n")


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("---\nname: x\ndescription: d\nwhen_to_use: w\n---\nb\n", "refuses 'when_to_use'"),
        ("---\nname: x\ndescription: d\nallowed-tools: Read\n---\nb\n", "refuses 'allowed-tools'"),
        (
            "---\nname: x\ndescription: d\nuser-invocable: true\n---\nb\n",
            "refuses 'user-invocable'",
        ),
        (
            "---\nname: x\ndescription: d\ndisable-model-invocation: true\n---\nb\n",
            "refuses 'disable-model-invocation'",
        ),
        ("---\nname: x\ndescription: d\nmodel: m\n---\nb\n", "field 'model' is not supported"),
        (
            "---\nname: x\ndescription: d\nmetadata:\n  django-spec-agents.route: a\n---\nb\n",
            "key 'django-spec-agents.route' is not supported",
        ),
        (
            "---\nname: x\ndescription: d\nmetadata:\n  django-spec-agents.auto-load: 'true'\n"
            "---\nb\n",
            "auto-loads but names no route",
        ),
        (
            "---\nname: x\ndescription: d\nmetadata:\n  django-spec-agents.routes: a\n"
            "  django-spec-agents.auto-load: yes\n---\nb\n",
            "true or false",
        ),
        ("---\nname: x\ndescription: d\nmetadata: a\n---\nb\n", "block of indented entries"),
        ("---\nname: x\ndescription:\n  - a\n---\nb\n", "nested under `metadata` only"),
        (
            "---\nname: x\nlicense: MIT\n  django-spec-agents.routes: a\ndescription: d\n---\nb\n",
            "nested under `metadata` only",
        ),
        (
            "---\nname: x\ndescription: d\ndjango-spec-agents.routes: a\n---\nb\n",
            "field 'django-spec-agents.routes' is not supported",
        ),
        ("---\nname: x\ndescription d\n---\nb\n", "one-line"),
        ("---\nname: x\nmetadata:\n  a\n---\nb\n", "one-line"),
        ("---\nname: x\nmetadata:\n  a:\n    b: c\n---\nb\n", "nested maps are not read"),
        ("---\nname: x\nmetadata:\n  a: b\n c: d\n---\nb\n", "one indentation"),
        ("---\nmetadata:\n  a: b\nname: [x]\n---\nb\n", "'name' value needs quotes"),
        ("---\nname: x\nname: y\n---\nb\n", "repeats 'name'"),
        ("---\nname: x\nmetadata:\n  a: b\n  a: c\n---\nb\n", "repeats 'a'"),
        ("---\nname: x\n---\nb\n", "no 'description'"),
        ("---\ndescription: d\n---\nb\n", "no 'name'"),
        ("---\nname: Bad_Name\ndescription: d\n---\nb\n", "kebab-case"),
        ("name: x\n", "starts with a `---`"),
        (
            "---\nname: x\ndescription: d\nmetadata:\n  django-spec-agents.routes: a.b*\n---\nb\n",
            "one whole dot-segment",
        ),
        (
            "---\nname: x\ndescription: d\nmetadata:\n  django-spec-agents.routes: a..b\n---\nb\n",
            "one whole dot-segment",
        ),
    ],
)
def test_parse_refuses_what_a_guide_may_not_say(text: str, message: str) -> None:
    with pytest.raises(InvalidGuideError, match=message):
        parse_guide_md(text)


def test_a_guide_declared_in_code_must_route_to_auto_load() -> None:
    with pytest.raises(InvalidGuideError, match="auto-loads but names no route"):
        Guide(name="x", description="d", body="b", auto_load=True)


def test_a_refused_field_name_nested_under_metadata_is_host_metadata() -> None:
    guide = parse_guide_md("---\nname: x\ndescription: d\nmetadata:\n  when_to_use: y\n---\nb\n")

    assert (guide.name, guide.routes, guide.auto_load) == ("x", (), False)
    assert guide.metadata == (("when_to_use", "y"),)


def test_the_host_metadata_keys_are_kept_in_order_and_the_guide_still_hashes() -> None:
    guide = parse_guide_md(
        '---\nname: x\ndescription: d\nmetadata:\n  requires-permissions: "a.view b.change"\n'
        "  django-spec-agents.routes: agenda\n  owner: ops\n---\nb\n"
    )

    assert guide.metadata == (("requires-permissions", "a.view b.change"), ("owner", "ops"))
    assert dict(guide.metadata)["requires-permissions"].split() == ["a.view", "b.change"]
    assert {guide: 1}[guide] == 1


@pytest.mark.parametrize(
    "metadata",
    [
        "  outer: 1\n    inner: x\n",
        "  outer: 1\n    - url: https://x\n",
        "  outer: 1\n    django-spec-agents.tools: x\n",
    ],
)
def test_a_metadata_line_indented_deeper_than_the_first_entry_is_refused(metadata: str) -> None:
    with pytest.raises(InvalidGuideError, match="nested maps are not read"):
        parse_guide_md(f"---\nname: x\ndescription: d\nmetadata:\n{metadata}---\nb\n")


@pytest.mark.parametrize(
    "metadata",
    [
        "  keywords:\n    - one\n    - two\n",
        "  keywords:\n  - one\n",
        "  keywords:\n",
        "  owner: ops\n  - url: https://x\n",
        "  keywords: [a, b]\n",
        "  keywords: {a: b}\n",
        "  owner: ops\n  - one\n",
        "  - a\n",
    ],
)
def test_a_list_under_metadata_names_lists_not_quotes(metadata: str) -> None:
    with pytest.raises(InvalidGuideError, match="lists and nested maps are not read") as error:
        parse_guide_md(f"---\nname: x\ndescription: d\nmetadata:\n{metadata}---\nb\n")

    assert "quotes" not in str(error.value)
    assert "space-separated" in str(error.value)
